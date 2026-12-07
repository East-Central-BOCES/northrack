#!/usr/bin/env python3
"""Time a fresh hosted-Engine restore and return to the original Gluster lease."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import time

from cold_engine_recovery import witness
from engine_upgrade_lab import run, sha256
from release_old_hosted_engine import LOCK, bootstrap_address, guest as bootstrap_guest
from stage_handoff_replacement import NAME as NEW_NAME, NUMBER as NEW_HOST, PRIVATE as NEW_PRIVATE, send
from stage_old_hosted_engine_hosts import CASE, ENGINE, fixture, isolation, remote
from start_handoff_replacement import ENGINE_MAC, UNIT as NEW_UNIT
from start_old_hosted_engine import FIRST as OLD_HOST, PRIVATE as OLD_PRIVATE
from verify_old_hosted_engine import guest as old_guest


VM = 'HostedEngine'
LOCAL_VM = 'HostedEngineLocal'
OLD_VERSION = '4.4.8.6-1.el8'
NEW_VERSION = '4.5.6-1.el9'
OLD_BACKUP = '/root/nr-fullha-frozen/engine.backup'


def wait(label, operation, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = operation()
            if result:
                return result
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass
        time.sleep(5)
    raise RuntimeError(label + ' missed its deadline')


def he(host, arguments):
    return fixture(host, 'hosted-engine ' + arguments, 55)


def agent(host):
    return json.loads(he(host, '--vm-status --json'))


def vm_list(host):
    code = '''if test -s /etc/ovirt-hosted-engine/virsh_auth.conf; then
    uri='qemu:///system?authfile=/etc/ovirt-hosted-engine/virsh_auth.conf'
else
    uri=qemu:///system
fi
virsh -c "$uri" list --name'''
    return fixture(host, 'bash -c ' + shlex.quote(code)).splitlines()


def old_quiesced():
    return agent(OLD_HOST).get('global_maintenance') is True and not vm_list(OLD_HOST)


def stop_original():
    he(OLD_HOST, '--set-maintenance --mode=global')
    wait('Original global maintenance', lambda: agent(OLD_HOST).get('global_maintenance') is True, 100)


def stage_input(source, destination):
    argv = remote(NEW_HOST, 'install -m 0600 /dev/stdin ' + shlex.quote(destination))
    argv.remove('-n')
    with subprocess.Popen(source, stdout=subprocess.PIPE) as producer:
        try:
            subprocess.run(argv, stdin=producer.stdout, check=True, timeout=70)
        finally:
            producer.stdout.close()
        if producer.wait(timeout=20):
            raise RuntimeError('Isolated source transfer failed')


def freeze_backup():
    data = OLD_BACKUP
    cmd = (f'umask 077 && mkdir -m 0700 {str(Path(data).parent)} && systemctl stop ovirt-engine'
           f' && engine-backup --mode=backup --scope=all --file={data} --log={data}.log >/dev/null'
           f' && engine-backup --mode=verify --file={data} --log={data}.verify.log >/dev/null')
    run(*old_guest(cmd), timeout=720)
    digest = run(*old_guest('sha256sum ' + data), timeout=45).stdout.split()[0]
    backup = CASE / 'frozen-old.backup'
    with backup.open('xb') as output:
        subprocess.run(old_guest('cat ' + data), stdout=output, check=True, timeout=90)
    if sha256(backup) != digest:
        raise RuntimeError('Old backup transfer checksum mismatch')
    manifest = CASE / 'frozen-old.backup.sha256'
    manifest.write_text(digest + '\n')
    return backup, manifest


def ready_status(host, version, ca, old):
    private = OLD_PRIVATE if host == OLD_HOST else NEW_PRIVATE
    if host == NEW_HOST and not fixture(host, 'test ! -s /etc/ovirt-hosted-engine/hosted-engine.conf || echo configured'):
        result = fixture(host, 'systemctl show ' + NEW_UNIT + ' -p Result --value')
        if result not in ('', 'success'):
            raise RuntimeError('Replacement installer failed before configuring its HA lease')
        return False
    if fixture(host, 'systemctl is-active ovirt-ha-broker || true') != 'active':
        return False
    expected_domain = 'nr-fullha-old' if host == OLD_HOST else 'nr-fullha-new'
    storage_id = old['storage_id'] if host == OLD_HOST else None
    vm_id = old['vm_id'] if host == OLD_HOST else None
    old_hosts = old.get('hosts', ['nr-fullha-el8-21'])
    expected_hosts = old_hosts if host == OLD_HOST else [*old_hosts, NEW_NAME]
    code = f'''import hashlib, json, socket
from pathlib import Path
import ovirtsdk4
p=Path({private!r})
cafile=p/'old-engine-ca.pem'
assert hashlib.sha256(cafile.read_bytes()).hexdigest() == {ca!r}
assert socket.gethostbyname('ovirt-mgr.ecboces.org') == {ENGINE!r}
with ovirtsdk4.Connection(url='https://ovirt-mgr.ecboces.org/ovirt-engine/api',
                          username='admin@internal', password=(p/'admin').read_text().strip(),
                          ca_file=str(cafile), timeout=20) as conn:
    sys=conn.system_service()
    version=sys.get().product_info.version.full_version
    assert version == {version!r}
    domains=[d for d in sys.storage_domains_service().list() if d.name == {expected_domain!r}]
    vms=[v for v in sys.vms_service().list(search='name=HostedEngine') if v.name == 'HostedEngine']
    hosts={{h.name:h.status.value for h in sys.hosts_service().list()}}
    assert len(domains)==1 and domains[0].storage.type.value=='glusterfs'
    assert len(vms)==1 and vms[0].status.value=='up'
    assert all(hosts.get(h)=='up' for h in {expected_hosts!r})
    assert {storage_id!r} is None or domains[0].id == {storage_id!r}
    assert {vm_id!r} is None or vms[0].id == {vm_id!r}
    print(json.dumps({{'version':version,'vm_id':vms[0].id,'storage_id':domains[0].id,'hosts':hosts}}))
'''
    state = agent(host)
    live = [entry for entry in state.values() if isinstance(entry, dict)
            and entry.get('engine-status', {}).get('vm') == 'up'
            and entry['engine-status'].get('health') == 'good'
            and entry.get('conf_on_shared_storage') and entry.get('live-data')]
    if state.get('global_maintenance') is not False or len(live) != 1:
        return False
    if vm_list(host) != [VM]:
        return False
    result = json.loads(fixture(host, '/usr/bin/python3 -c ' + shlex.quote(code)))
    observed = fixture(host, "awk -F= '$1==\"sdUUID\" {print $2}' /etc/ovirt-hosted-engine/hosted-engine.conf")
    if result['storage_id'] != observed:
        raise RuntimeError('Hosted-Engine shared domain does not match the active storage lease configuration')
    result['ha_ready'] = True
    return result


def release_new_bootstrap():
    logs = fixture(NEW_HOST, f"grep -Eo 'Pause execution until /tmp/ansible\\.[A-Za-z0-9_-]+_he_setup_lock is removed' {NEW_PRIVATE}/bootstrap.log || true")
    locks = set(re.findall(LOCK, logs))
    if len(locks) != 1 or not old_quiesced():
        return False
    lock = locks.pop()
    fixture(NEW_HOST, 'test -f ' + shlex.quote(lock))
    address = bootstrap_address(NEW_HOST, ENGINE_MAC, 'nr_fullha_new_bootstrap')
    source = Path(__file__).with_name('full_handoff_restore_guard.py').read_text()
    check = source + '''
isolation()
assert not Path('/etc/pki/ovirt-engine/ca.pem').exists()
assert not Path('/root/engine_backup').exists()
assert subprocess.run(['systemctl','is-active','--quiet','ovirt-engine']).returncode != 0
print('replacement-bootstrap-isolated')
'''
    if bootstrap_guest(address, check, NEW_HOST).strip() != 'replacement-bootstrap-isolated':
        raise RuntimeError('Replacement bootstrap isolation did not pass')
    fixture(NEW_HOST, 'ip -4 rule del priority 22000')
    fixture(NEW_HOST, 'rm -- ' + shlex.quote(lock))
    return True


def stop_replacement():
    fixture(NEW_HOST, 'systemctl stop ' + NEW_UNIT + ' || true', 100)
    any_engine = vm_list(NEW_HOST)
    if set(any_engine) - {VM, LOCAL_VM}:
        raise RuntimeError('Replacement fixture hosts an unexpected VM')
    if VM in any_engine:
        he(NEW_HOST, '--set-maintenance --mode=global')
        wait('Replacement global maintenance',
             lambda: agent(NEW_HOST).get('global_maintenance') is True, 100)
        he(NEW_HOST, '--vm-shutdown')
    elif not any_engine:
        # A failed installer can leave enabled HA agents with a shared lease.
        if fixture(NEW_HOST, 'test ! -s /etc/ovirt-hosted-engine/hosted-engine.conf || echo configured'):
            he(NEW_HOST, '--set-maintenance --mode=global')
            wait('Replacement global maintenance',
                 lambda: agent(NEW_HOST).get('global_maintenance') is True, 100)
    if LOCAL_VM in any_engine:
        fixture(NEW_HOST, 'virsh -c qemu:///system shutdown HostedEngineLocal')
    wait('Replacement VM powered off', lambda: not vm_list(NEW_HOST), 180)
    state = fixture(NEW_HOST, 'systemctl show ' + NEW_UNIT + ' -p ActiveState --value')
    if state not in ('inactive', 'failed'):
        raise RuntimeError('Replacement installer can still reclaim the shared management identity')


def rollback_status():
    return ('ASSISTED_RECOVERY' if fixture(OLD_HOST,
            'test ! -s ' + OLD_PRIVATE + '/original-known-good-recovery.vm.conf || echo assisted') else 'PASS')


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise RuntimeError('Expected the north32 rehearsal hypervisor')
    os.umask(0o077)
    isolation()
    old = json.loads((CASE / 'old-engine-ready.json').read_text())
    for marker in ('old-storage.json', 'replacement-storage.json', 'replacement-host.json'):
        if json.loads((CASE / marker).read_text()).get('status') != 'PASS':
            raise RuntimeError('Unverified staging receipt: ' + marker)
    ca_path = CASE / 'old-engine-ca.pem'
    ca = hashlib.sha256(ca_path.read_bytes()).hexdigest()
    if old['ca_sha256'] != ca or (CASE / 'frozen-old.backup').exists():
        raise RuntimeError('Unexpected old CA or prior handoff state')
    if not (CASE / 'replacement-appliance.sha256').exists() or vm_list(NEW_HOST):
        raise RuntimeError('Replacement fixture or retained media are not ready')
    baseline = ready_status(OLD_HOST, OLD_VERSION, ca, old)
    if not baseline:
        raise RuntimeError('Original hosted Engine is not healthy')
    send(ca_path, NEW_PRIVATE + '/old-engine-ca.pem')
    stage_input(remote(OLD_HOST, 'cat ' + OLD_PRIVATE + '/admin'), NEW_PRIVATE + '/admin')
    observations = {'before': witness()}
    print('Original hosted Engine and its authenticated inventory verified', flush=True)
    progress = {}
    started = time.monotonic()
    try:
        stop_original()
        outage = time.monotonic()
        backup, manifest = freeze_backup()
        progress['fresh_backup_seconds'] = round(time.monotonic() - outage, 1)
        he(OLD_HOST, '--vm-shutdown')
        wait('Original powered off', old_quiesced, 180)
        observations['outage'] = witness()
        send(backup, NEW_PRIVATE + '/frozen-old.backup')
        send(manifest, NEW_PRIVATE + '/frozen-old.backup.sha256')
        context = 'unconfined_u:unconfined_r:unconfined_t:s0-s0:c0.c1023'
        if fixture(NEW_HOST, 'id -Z') != context:
            raise RuntimeError('Unexpected replacement sudo SELinux context')
        fixture(NEW_HOST, f'systemd-run --unit={NEW_UNIT} --property=RuntimeMaxSec=5500 '
                f'--property=SELinuxContext={context} /usr/bin/python3 {NEW_PRIVATE}/start_handoff_replacement.py')
        wait('Replacement bootstrap isolation and release', release_new_bootstrap, 1400)
        replacement = wait('Replacement management and lease acceptance',
                           lambda: ready_status(NEW_HOST, NEW_VERSION, ca, old), 2700)
        if not old_quiesced():
            raise RuntimeError('The original Engine must remain globally quiesced through replacement acceptance')
        observations['replacement'] = witness()
        progress['outage_to_replacement_seconds'] = round(time.monotonic() - outage, 1)
        progress['maintenance_to_replacement_seconds'] = round(time.monotonic() - started, 1)
        print('Replacement hosted Engine and original host management verified', flush=True)
    finally:
        return_started = time.monotonic()
        print('Returning management to the original hosted Engine', flush=True)
        stop_replacement()
        if agent(OLD_HOST).get('global_maintenance') is True:
            if vm_list(OLD_HOST):
                run(*old_guest('systemctl start ovirt-engine'), timeout=120)
            he(OLD_HOST, '--set-maintenance --mode=none')
        original = wait('Original hosted Engine and original storage lease',
                        lambda: ready_status(OLD_HOST, OLD_VERSION, ca, old), 600)
        observations['return'] = witness()
        progress['return_seconds'] = round(time.monotonic() - return_started, 1)
        print(json.dumps({'status':'original-accepted','timings':progress}), flush=True)
    result = {'status': rollback_status(), 'method': 'fresh-native-hosted-engine-handoff',
              'shared_endpoint': ENGINE, 'backup_sha256': manifest.read_text().strip(),
              'timings': progress, 'old_before': baseline, 'replacement': replacement,
              'old_returned': original, 'workload_witness': observations}
    (CASE / 'full-handoff-timing.json').write_text(json.dumps(result, indent=2) + '\n')


def resume():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise RuntimeError('Expected the north32 rehearsal hypervisor')
    os.umask(0o077)
    isolation()
    receipt = CASE / 'full-handoff-timing.json'
    backup = CASE / 'frozen-old.backup'
    checksum = (CASE / 'frozen-old.backup.sha256').read_text().strip()
    old = json.loads((CASE / 'old-engine-ready.json').read_text())
    anchor = json.loads((CASE / 'timing-resume-anchor.json').read_text())
    if (receipt.exists() or not old_quiesced() or sha256(backup) != checksum
            or not (CASE / 'new-bootstrap-known-hosts').is_file()):
        raise RuntimeError('Expected the verified deployment already in flight')
    ca = old['ca_sha256']
    observations = {'resume': witness()}
    try:
        replacement = wait('Replacement management and lease acceptance',
                           lambda: ready_status(NEW_HOST, NEW_VERSION, ca, old), 4000)
        if not old_quiesced():
            raise RuntimeError('Original Engine must remain quiesced at replacement acceptance')
        observations['replacement'] = witness()
        replacement_at = time.time()
        print('Replacement hosted Engine and original host management verified', flush=True)
    finally:
        return_started = time.monotonic()
        print('Returning management to the original hosted Engine', flush=True)
        stop_replacement()
        he(OLD_HOST, '--set-maintenance --mode=none')
        original = wait('Original hosted Engine and original storage lease',
                        lambda: ready_status(OLD_HOST, OLD_VERSION, ca, old), 600)
        observations['return'] = witness()
        return_seconds = round(time.monotonic() - return_started, 1)
        print(json.dumps({'status':'original-accepted','return_seconds':return_seconds}), flush=True)
    result = {'status': rollback_status(), 'method': 'fresh-native-hosted-engine-handoff',
              'shared_endpoint': ENGINE, 'backup_sha256': checksum,
              'timings': {'elapsed_since_verified_original_baseline_seconds':
                          round(replacement_at - anchor['before_freeze_epoch_seconds'], 1),
                          'elapsed_since_verified_backup_copy_seconds':
                          round(replacement_at - backup.stat().st_mtime, 1),
                          'return_seconds': return_seconds},
              'old_before': old, 'replacement': replacement, 'old_returned': original,
              'workload_witness': observations}
    receipt.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result['timings']), flush=True)


if __name__ == '__main__':
    {'start': main, 'resume': resume}[sys.argv[1] if len(sys.argv) > 1 else 'start']()
