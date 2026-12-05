#!/usr/bin/env python3
"""Test a cold copy of only the standalone quarantined candidate Engine."""
import grp
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import xml.etree.ElementTree as ET

from engine_upgrade_lab import STATE, IMAGES, run
from engine_restore_vm import validate_network

ROOT=STATE/'ha-20261205'
DOMAIN='nr-engine-restore'


def engine(command):
    return ['ssh','-T','-n','-i',str(STATE/'operator'),'-o','BatchMode=yes','-o','ConnectTimeout=8',
            '-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(STATE/'known_hosts'),
            'labadmin@172.31.241.10',command]


def witness():
    code="import hashlib,json; from pathlib import Path; p=Path('/var/tmp/nr-compat-persistent.bin'); print(json.dumps({'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size,'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip()}))"
    result=run('ssh','-T','-n','-i',str(ROOT/'witness-key'),'-o','BatchMode=yes','-o','ConnectTimeout=8',
        '-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(ROOT/'witness-known-hosts'),
        'rocky@172.31.241.50',"python3 - <<'NR_PY'\n"+code+'\nNR_PY\n',timeout=30)
    value=json.loads(result.stdout)
    before=json.loads((ROOT/'witness.json').read_text())
    if any(value[k]!=before[k] for k in ('sha256','bytes','boot_id')):
        raise RuntimeError('Workload data or boot identity changed during management recovery')
    return value


def wait_off(seconds=180):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        if run('virsh','domstate',DOMAIN).stdout.strip()=='shut off': return
        time.sleep(3)
    raise RuntimeError('Candidate did not shut down gracefully')


def api_ready():
    code="""import sys,json,hashlib
from pathlib import Path
sys.path.insert(0,'/opt/northrack-rehearsal/lab')
from compat_runtime import guard,connect
from prepare_ha_recovery import inventory,ROOT
guard()
with connect() as c:
    s=c.system_service()
    assert inventory(s)==json.loads((ROOT/'inventory.json').read_text())
    expected={'nr-compat-el9a','nr-compat-el9b','nr-compat-el9c','nr-compat-el8a'}
    hosts=[h for h in s.hosts_service().list() if h.name in expected]
    assert len(hosts)==4 and all(h.status.value=='up' for h in hosts)
    material=json.loads((ROOT/'recovery-material.json').read_text())
    assert hashlib.sha256(Path('/etc/pki/ovirt-engine/ca.pem').read_bytes()).hexdigest()==material['ca_sha256']
    print(json.dumps({'api':'ready','inventory_matches':True,'ca_matches':True,'hosts_up':4}))
"""
    deadline=time.monotonic()+420
    while time.monotonic()<deadline:
        result=subprocess.run(engine("sudo -n python3 - <<'NR_PY'\n"+code+'NR_PY\n'),capture_output=True,text=True,timeout=45)
        if result.returncode==0: return json.loads(result.stdout)
        time.sleep(5)
    raise RuntimeError('Recovered candidate API/inventory readiness expired')


def main():
    if os.geteuid() or socket.gethostname().split('.')[0]!='north32':
        raise SystemExit('Restricted to the disposable north32 hypervisor')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI']='qemu:///system'
    if (ROOT/'cold-recovery.json').exists():
        raise SystemExit('Cold recovery state exists; inspect before retrying')
    material=json.loads((ROOT/'recovery-material.json').read_text())
    retained=json.loads((ROOT/'offhost-verified.json').read_text())
    for key in ('backup_sha256','rpm_archive_sha256'):
        if retained.get(key)!=material[key]: raise RuntimeError('Off-host retention must be verified first')
    validate_network(run('virsh','net-dumpxml','nr-engine-quarantine').stdout)
    guard=run('nft','list','table','inet','nr_engine_rehearsal').stdout
    if not all(any(rule in line and line.rstrip().endswith('drop') for line in guard.splitlines())
               for rule in ('iifname "nrequar0" oifname != "nrequar0"','oifname "nrequar0" iifname != "nrequar0"')):
        raise RuntimeError('Quarantine forwarding guards are missing')
    xml=ET.fromstring(run('virsh','dumpxml',DOMAIN,'--inactive').stdout)
    nics=xml.findall('./devices/interface'); disks=xml.findall("./devices/disk[@device='disk']")
    if (len(nics)!=1 or nics[0].find('source').get('network')!='nr-engine-quarantine'
            or nics[0].find('mac').get('address')!='52:54:00:ec:45:11' or len(disks)!=1):
        raise RuntimeError('Unexpected standalone candidate identity')
    disk=disks[0]; original=Path(disk.find('source').get('file')).resolve()
    if original!=IMAGES/'restore-upgrade-attempt2.qcow2':
        raise RuntimeError('Candidate is not using the known rehearsal overlay')
    target=IMAGES/'candidate-recovery-20261205.qcow2'
    if target.exists() or (ROOT/'original-engine.xml').exists():
        raise RuntimeError('Partial checkpoint exists; inspect before an explicit retry')
    (ROOT/'original-engine.xml').write_text(ET.tostring(xml,encoding='unicode'))
    observations=[{'stage':'before-management-stop',**witness()}]
    changed=False
    started=time.monotonic()
    try:
        run('virsh','shutdown',DOMAIN); wait_off()
        observations.append({'stage':'engine-off',**witness()})
        run('qemu-img','convert','-f','qcow2','-O','qcow2',str(original),str(target),timeout=600)
        run('qemu-img','check','-f','qcow2',str(target),timeout=120)
        os.chown(target,0,grp.getgrnam('qemu').gr_gid); os.chmod(target,0o660)
        run('restorecon',str(target))
        observations.append({'stage':'cold-copy-ready',**witness()})
        disk.find('source').set('file',str(target))
        for backing in disk.findall('backingStore'): disk.remove(backing)
        replacement=ROOT/'recovery-engine.xml'; replacement.write_text(ET.tostring(xml,encoding='unicode'))
        run('virsh','define',str(replacement)); changed=True
        run('virsh','start',DOMAIN)
        checked=api_ready()
        observations.append({'stage':'after-engine-api',**witness()})
        result={'status':'PASS','stage':'standalone-candidate-cold-recovery','engine':'4.5.6-1.el9',
                'api':checked,'observations':observations,'original_overlay_preserved':str(original),
                'running_recovery_copy':str(target),'elapsed_seconds':round(time.monotonic()-started,1),
                'self_hosted_ha_verified':False,'production_44_rollback_verified':False,'production_modified':False}
        (ROOT/'cold-recovery.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result),flush=True)
    except Exception:
        if changed:
            state=run('virsh','domstate',DOMAIN).stdout.strip()
            if state!='shut off':
                run('virsh','shutdown',DOMAIN); wait_off()
            run('virsh','define',str(ROOT/'original-engine.xml'))
            run('virsh','start',DOMAIN)
            api_ready()
        elif run('virsh','domstate',DOMAIN).stdout.strip()=='shut off':
            run('virsh','start',DOMAIN)
        raise


if __name__=='__main__':
    main()
