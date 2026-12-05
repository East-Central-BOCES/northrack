#!/usr/bin/env python3
"""Upload and exercise one disposable VM on the isolated replica-three domain."""
import argparse
import hashlib
import json
import subprocess
import time
from pathlib import Path
import xml.etree.ElementTree as ET

import ovirtsdk4.types as types
import yaml
from ovirt_imageio import client
from compat_runtime import guard, connect, ssh, save, wait, STATE, CLUSTER_NAME, DC_NAME, VOLUME

NAME = 'nr-compat-workload'
IMAGE_SHA = '4f88f4209de50813d8054ab97309e7169a580206a0c4ea04f375d36c4846d50e'
FILE = '/var/tmp/nr-compat-persistent.bin'
DATA = bytes(range(256)) * 16384
DATA_SHA = hashlib.sha256(DATA).hexdigest()
KEY = Path('/root/.ssh/nr-compat-workload')


def state():
    return json.loads((STATE / 'vm.json').read_text())


def guest(command, check=True):
    return subprocess.run(['ssh', '-T', '-n', '-i', str(KEY),
        '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=accept-new',
        '-o', 'UserKnownHostsFile=' + str(STATE / 'guest-known-hosts'),
        'rocky@172.31.241.50', command], capture_output=True, text=True, check=check, timeout=120)


def probe(create_file=False):
    code = 'import hashlib,json,os,subprocess\nfrom pathlib import Path\np=Path(' + repr(FILE) + ')\n'
    if create_file:
        code += '''assert not p.exists()
with p.open('wb') as f:
    f.write(bytes(range(256))*16384); f.flush(); os.fsync(f.fileno())
fd=os.open(str(p.parent),os.O_DIRECTORY); os.fsync(fd); os.close(fd)
'''
    code += '''result={'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'bytes':p.stat().st_size,
        'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
        'selinux':subprocess.check_output(['getenforce'],text=True).strip(),
        'default_routes':json.loads(subprocess.check_output(['ip','-j','-4','route','show','default'],text=True))}
print(json.dumps(result))
'''
    result = json.loads(guest("python3 - <<'NR_PY'\n" + code + 'NR_PY\n').stdout)
    if result['sha256'] != DATA_SHA or result['bytes'] != len(DATA) or result['selinux'] != 'Enforcing' or result['default_routes']:
        raise RuntimeError('Guest data, SELinux or route check failed')
    return result


def guest_ready(previous_boot=None, seconds=600):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        result = guest('cat /proc/sys/kernel/random/boot_id', check=False)
        if result.returncode == 0 and (previous_boot is None or result.stdout.strip() != previous_boot):
            return result.stdout.strip()
        time.sleep(5)
    raise RuntimeError('Guest SSH/boot readiness deadline expired')


def vm_service(system):
    saved = state()
    service = system.vms_service().vm_service(saved['vm_id'])
    actual = service.get()
    if actual.name != NAME or actual.cluster.id != saved['cluster_id']:
        raise RuntimeError('Disposable VM identity differs from its receipt')
    attachments = service.disk_attachments_service().list()
    if len(attachments) != 1 or attachments[0].disk.id != saved['disk_id']:
        raise RuntimeError('Unexpected VM disk attachment')
    return service


def create(resume):
    existing = (STATE / 'vm.json').exists()
    if existing and not resume:
        raise RuntimeError('VM state exists; inspect and request explicit --resume')
    image = STATE / 'cloud.qcow2'
    digest = hashlib.sha256()
    with image.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    if digest.hexdigest() != IMAGE_SHA:
        raise RuntimeError('Workload image checksum mismatch')
    with connect() as connection:
        system = connection.system_service()
        storage = json.loads((STATE / 'storage-domain.json').read_text())
        cluster = system.clusters_service().cluster_service(storage['cluster_id']).get()
        if cluster.name != CLUSTER_NAME or cluster.data_center.id != storage['data_center_id']:
            raise RuntimeError('Unexpected test cluster identity')
        if not existing:
            if system.vms_service().list(search='name=' + NAME) or system.disks_service().list(search='name=' + NAME + '-root'):
                raise RuntimeError('Untracked resource has the fixture name')
            info = json.loads(subprocess.check_output(['qemu-img','info','--output=json',str(image)],text=True))
            disk = system.disks_service().add(types.Disk(name=NAME + '-root', format=types.DiskFormat.COW,
                sparse=True, provisioned_size=info['virtual-size'], storage_domains=[types.StorageDomain(id=storage['id'])]))
            saved = {'disk_id': disk.id, 'cluster_id': cluster.id, 'data_center_id': storage['data_center_id'],
                     'image_sha256': IMAGE_SHA, 'phase': 'disk-created'}
            save('vm.json', saved)
        else:
            saved = state()
        disk_service = system.disks_service().disk_service(saved['disk_id'])
        wait(disk_service.get, lambda d:d.status == types.DiskStatus.OK, 'disposable disk creation', 240)
        if saved['phase'] in ('disk-created','upload-failed'):
            if saved.get('vm_id'):
                raise RuntimeError('Refusing upload after VM creation')
            transfers = system.image_transfers_service()
            transfer = transfers.add(types.ImageTransfer(disk=types.Disk(id=saved['disk_id']),
                format=types.DiskFormat.RAW, direction=types.ImageTransferDirection.UPLOAD,
                inactivity_timeout=180, timeout_policy=types.ImageTransferTimeoutPolicy.CANCEL))
            transfer_service = transfers.image_transfer_service(transfer.id)
            try:
                ready = wait(transfer_service.get, lambda t:t.phase == types.ImageTransferPhase.TRANSFERRING,
                             'image upload readiness', 120)
                print(json.dumps({'stage':'image-upload-started'}),flush=True)
                client.upload(str(image),ready.transfer_url,'/etc/pki/ovirt-engine/ca.pem',secure=True,
                              proxy_url=ready.proxy_url,max_workers=2,disk_is_zero=saved['phase']=='disk-created')
                transfer_service.finalize()
                done = wait(transfer_service.get,lambda t:t.phase in (types.ImageTransferPhase.FINISHED_SUCCESS,
                    types.ImageTransferPhase.FINISHED_FAILURE),'image upload finalization',240)
                if done.phase != types.ImageTransferPhase.FINISHED_SUCCESS:
                    raise RuntimeError('Image upload did not finish successfully')
            except Exception:
                transfer_service.cancel()
                saved['phase']='upload-failed'; save('vm.json',saved)
                raise
            saved['phase']='image-uploaded'; save('vm.json',saved)
        KEY.parent.mkdir(mode=0o700,exist_ok=True)
        subprocess.run(['restorecon','-RF',str(KEY.parent)],check=True)
        if not KEY.exists():
            subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(KEY)],check=True)
        subprocess.run(['restorecon',str(KEY),str(KEY.with_suffix('.pub'))],check=True)
        if not saved.get('vm_id'):
            custom = {'write_files':[
                {'path':'/etc/chrony.conf','permissions':'0644','content':'server 172.31.241.1 iburst\nmakestep 1.0 3\nrtcsync\n'},
                {'path':'/etc/resolv.conf','permissions':'0644','content':'# Isolated disposable workload\n'},
                {'path':'/etc/sysctl.d/90-rehearsal.conf','permissions':'0644','content':
                 'net.ipv6.conf.all.accept_ra=0\nnet.ipv6.conf.default.accept_ra=0\nnet.ipv6.conf.all.autoconf=0\nnet.ipv6.conf.default.autoconf=0\n'}],
                'runcmd':[['systemctl','restart','chronyd'],['sysctl','--system']]}
            vm = system.vms_service().add(types.Vm(name=NAME,description='Disposable candidate Engine and replica-three VM test',
                cluster=types.Cluster(id=cluster.id),template=types.Template(name='Blank'),
                memory=2*1024**3,memory_policy=types.MemoryPolicy(guaranteed=1024**3),
                cpu=types.Cpu(topology=types.CpuTopology(sockets=1,cores=2,threads=1)),
                bios=types.Bios(type=types.BiosType.Q35_SEA_BIOS),
                os=types.OperatingSystem(type='rhel_9x64',boot=types.Boot(devices=[types.BootDevice.HD])),
                initialization=types.Initialization(host_name=NAME,user_name='rocky',
                    authorized_ssh_keys=KEY.with_suffix('.pub').read_text().strip(),
                    custom_script=yaml.safe_dump(custom,sort_keys=False),
                    nic_configurations=[types.NicConfiguration(name='eth0',on_boot=True,
                        boot_protocol=types.BootProtocol.STATIC,ip=types.Ip(version=types.IpVersion.V4,
                            address='172.31.241.50',netmask='255.255.255.0'))]),
                placement_policy=types.VmPlacementPolicy(affinity=types.VmAffinity.MIGRATABLE)))
            saved['vm_id']=vm.id; saved['phase']='vm-created'; save('vm.json',saved)
        service=system.vms_service().vm_service(saved['vm_id'])
        if service.get().name != NAME or service.get().cluster.id != cluster.id:
            raise RuntimeError('Unexpected partially created VM identity')
        wait(service.get,lambda v:v.status == types.VmStatus.DOWN,'VM definition readiness')
        if not service.disk_attachments_service().list():
            service.disk_attachments_service().add(types.DiskAttachment(disk=types.Disk(id=saved['disk_id']),
                interface=types.DiskInterface.VIRTIO_SCSI,bootable=True,active=True))
        if not service.nics_service().list():
            networks={n.id for n in system.networks_service().list() if n.name=='ovirtmgmt' and n.data_center.id==saved['data_center_id']}
            profiles=[p for p in system.vnic_profiles_service().list() if p.name=='ovirtmgmt' and p.network.id in networks]
            if len(profiles)!=1: raise RuntimeError('Expected one workload management vNIC profile')
            service.nics_service().add(types.Nic(name='nic1',interface=types.NicInterface.VIRTIO,
                vnic_profile=types.VnicProfile(id=profiles[0].id)))
        vm_service(system)
        saved['phase']='ready'; save('vm.json',saved)
        print(json.dumps({'status':'PASS','stage':'workload-created','vm_id':saved['vm_id'],'disk_id':saved['disk_id']}),flush=True)


def lifecycle(resume=False):
    saved=state()
    if saved['phase'] != 'ready' or ((STATE/'lifecycle-started.json').exists() and not resume):
        raise RuntimeError('Lifecycle requires a newly created VM; inspect retained phase before retrying')
    observations=json.loads((STATE/'lifecycle-observations.json').read_text()) if resume else []
    save('lifecycle-started.json',{'vm_id':saved['vm_id']})
    with connect() as connection:
        system=connection.system_service(); service=vm_service(system)
        hosts={h.name.removeprefix('nr-compat-'):h for h in system.hosts_service().list() if h.cluster.id==saved['cluster_id']}
        if set(hosts)!={'el9a','el9b','el9c'} or any(h.status.value!='up' for h in hosts.values()):
            raise RuntimeError('Three test hosts must be Up')
        def boot(name,initial):
            actual=service.get()
            if actual.status==types.VmStatus.DOWN:
                service.start(use_cloud_init=initial,vm=types.Vm(placement_policy=types.VmPlacementPolicy(
                    affinity=types.VmAffinity.MIGRATABLE,hosts=[types.Host(id=hosts[name].id)])))
            elif actual.status!=types.VmStatus.UP or actual.host.id!=hosts[name].id:
                raise RuntimeError('Unexpected VM state or placement before boot')
            wait(service.get,lambda v:v.status==types.VmStatus.UP and v.host.id==hosts[name].id,'VM boot',240)
            guest_ready()
        if not observations:
            boot('el9a',True)
            guest('sudo -n timeout 180 cloud-init status --wait')
            original=probe(create_file=True)
            observations.append({'step':'boot-and-fsync','host':'el9a',**original}); save('lifecycle-observations.json',observations)
        else:
            original=observations[0]
            probe()  # Verify the retained witness before continuing an explicit retry.
        current_host=next(name for name,h in hosts.items() if h.id==service.get().host.id)
        xml_program="from vdsm.common import libvirtconnection; import xml.etree.ElementTree as E,json; connection=libvirtconnection.get(); domain=connection.lookupByUUIDString("+repr(saved['vm_id'])+"); r=E.fromstring(domain.XMLDesc(0)); print(json.dumps({'machine':r.find('./os/type').get('machine'),'disks':[{'driver':d.find('driver').attrib,'source':d.find('source').attrib,'source_hosts':[h.attrib for h in d.findall('./source/host')]} for d in r.findall('./devices/disk') if d.get('device')=='disk']}))"
        config=json.loads(ssh(current_host,"python3 - <<'NR_PY'\n"+xml_program+'\nNR_PY\n').stdout)
        save('qemu-storage.json',config)
        for target in ('el9b','el9c'):
            if any(o['step']=='live-migrate' and o['host']==target for o in observations):
                continue
            if probe()['boot_id']!=original['boot_id']:
                raise RuntimeError('Guest restarted before completing live migration acceptance')
            if service.get().host.id!=hosts[target].id:
                service.migrate(host=types.Host(id=hosts[target].id))
            wait(service.get,lambda v:v.status==types.VmStatus.UP and v.host.id==hosts[target].id,'live migration to '+target,300)
            guest_ready(); checked=probe()
            if checked['boot_id']!=original['boot_id']: raise RuntimeError('Guest rebooted during live migration')
            observations.append({'step':'live-migrate','host':target,**checked}); save('lifecycle-observations.json',observations)
            print(json.dumps({'stage':'live-migration-passed','host':target}),flush=True)
        if not any(o['step']=='guest-reboot' for o in observations):
            before=probe()
            guest('sudo -n systemctl reboot',check=False)
            guest_ready(previous_boot=before['boot_id']); rebooted=probe()
            observations.append({'step':'guest-reboot','host':'el9c',**rebooted}); save('lifecycle-observations.json',observations)
        if not any(o['step']=='shutdown-and-start' for o in observations):
            previous_boot=observations[-1]['boot_id']
            if service.get().status==types.VmStatus.UP:
                previous_boot=probe()['boot_id']
                service.shutdown()
            wait(service.get,lambda v:v.status==types.VmStatus.DOWN,'graceful VM shutdown',240)
            boot('el9a',False); guest_ready(previous_boot=previous_boot); restarted=probe()
            observations.append({'step':'shutdown-and-start','host':'el9a',**restarted})
        save('lifecycle-observations.json',observations)
        saved['phase']='lifecycle-passed'; save('vm.json',saved)
        result={'status':'PASS','stage':'vm-storage-and-lifecycle','vm_id':saved['vm_id'],
                'observations':observations,'data_sha256':DATA_SHA,'data_bytes':len(DATA),
                'storage_backend':'replica-three-gluster','qemu':config,'network_faults_injected':False,
                'production_modified':False}
        save('lifecycle.json',result); print(json.dumps(result),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['create','lifecycle'])
    parser.add_argument('--resume',action='store_true')
    args=parser.parse_args(); guard()
    if args.action=='create': create(args.resume)
    else: lifecycle(args.resume)
