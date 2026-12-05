#!/usr/bin/env python3
"""Create only the disposable replica-three volume and its isolated storage domain."""
import argparse
import json
import xml.etree.ElementTree as ET

import ovirtsdk4.types as types
from compat_runtime import guard, connect, ssh, save, wait, storage_peers_healthy, STATE, EL9, DC_NAME, CLUSTER_NAME, VOLUME

BRICK = '/storage/ssd1/brick/nr-compat-vm'
BRICKS = {'172.31.242.' + str(n) + ':' + BRICK for n in EL9.values()}


def volume_info():
    root = ET.fromstring(ssh('el9a', 'gluster --xml volume info').stdout)
    if root.findtext('opRet') != '0':
        raise RuntimeError('Gluster volume inventory failed')
    volumes = root.findall('./volInfo/volumes/volume')
    if any(v.findtext('name') != VOLUME for v in volumes):
        raise RuntimeError('Unexpected volume in disposable fixture pool')
    return volumes[0] if volumes else None


def validate_volume(volume):
    actual = {b.findtext('name') or (b.text or '').strip() for b in volume.findall('./bricks/brick')}
    if volume.findtext('replicaCount') != '3' or actual != BRICKS:
        raise RuntimeError('Volume does not match the three disposable SSD bricks')


def topology(system):
    receipt = json.loads((STATE / 'datacenter.json').read_text())
    cluster = system.clusters_service().cluster_service(receipt['cluster_id']).get()
    dc = system.data_centers_service().data_center_service(receipt['data_center_id']).get()
    if cluster.name != CLUSTER_NAME or dc.name != DC_NAME or cluster.data_center.id != dc.id:
        raise RuntimeError('Unexpected workload data center or cluster')
    hosts = [h for h in system.hosts_service().list() if h.cluster.id == cluster.id]
    if {h.name for h in hosts} != {'nr-compat-' + name for name in EL9} or any(h.status.value != 'up' for h in hosts):
        raise RuntimeError('All three EL9 fixtures must be Up in the workload cluster')
    return dc, cluster, hosts


def create():
    with connect() as connection:
        system = connection.system_service()
        dc, cluster, hosts = topology(system)
        # Explicit pool stage, after enrollment and the scoped RPC allowlist.
        if not cluster.gluster_service:
            system.clusters_service().cluster_service(cluster.id).update(types.Cluster(gluster_service=True))
        for name in ('el9b', 'el9c'):
            ssh('el9a', 'gluster peer probe ' + name + '.rehearsal.test')
        def connected():
            result = []
            for name in EL9:
                root = ET.fromstring(ssh(name, 'gluster --xml peer status').stdout)
                peer = root.findall('./peerStatus/peer')
                result.append(root.findtext('opRet') == '0' and len(peer) == 2
                              and all(p.findtext('connected') == '1' and p.findtext('state') == '3' for p in peer))
            return all(result)
        wait(connected, bool, 'three connected Gluster peers', 240)
        for name in EL9:
            for other, number in EL9.items():
                if other != name:
                    ssh(name, 'gluster peer probe 172.31.242.' + str(number))
        def storage_aliases_connected():
            for name in EL9:
                expected = {'172.31.242.' + str(n) for other,n in EL9.items() if other != name}
                if not storage_peers_healthy(ssh(name, 'gluster --xml peer status').stdout, expected):
                    return False
            return True
        wait(storage_aliases_connected, bool, 'storage aliases known on every peer', 90)
        current = volume_info()
        if current is None:
            # Validate every mounted device and brick before changing any of them.
            for name in EL9:
                code = """import json,sys
from pathlib import Path
sys.path.insert(0,'/opt/northrack-compat/tools')
from discover_host import discover
actual=discover(); configured=json.loads(Path('/etc/northrack/host.json').read_text())
assert all(configured.get(k)==v for k,v in actual.items())
p=Path('/storage/ssd1/brick/nr-compat-vm')
assert not p.is_symlink() and (not p.exists() or not any(p.iterdir()))
"""
                ssh(name, "python3 - <<'NR_PY'\n" + code + 'NR_PY\n')
            for name in EL9:
                ssh(name, 'install -d -o vdsm -g kvm -m 0755 ' + BRICK + ' && restorecon -RF ' + BRICK)
            ssh('el9a', 'gluster volume create ' + VOLUME + ' replica 3 transport tcp ' + ' '.join(sorted(BRICKS)))
        else:
            validate_volume(current)
        ssh('el9a', 'gluster volume set ' + VOLUME + ' group virt')
        ssh('el9a', 'gluster volume set ' + VOLUME + ' cluster.quorum-type auto')
        ssh('el9a', 'gluster volume set ' + VOLUME + ' storage.owner-uid 36')
        ssh('el9a', 'gluster volume set ' + VOLUME + ' storage.owner-gid 36')
        current = volume_info()
        validate_volume(current)
        if current.findtext('status') != '1':
            ssh('el9a', 'gluster volume start ' + VOLUME)
        current = volume_info()
        validate_volume(current)
        if current.findtext('status') != '1':
            raise RuntimeError('Volume did not start')
        result = {'status': 'PASS', 'stage': 'replica-three-volume-started', 'volume': VOLUME,
                  'bricks': sorted(BRICKS), 'replica': 3, 'formatting_performed': False,
                  'options': {o.findtext('name'): o.findtext('value') for o in current.findall('./options/option')},
                  'production_modified': False}
        save('volume.json', result)
        print(json.dumps(result), flush=True)


def attach():
    current = volume_info()
    if current is None:
        raise RuntimeError('Create and verify the disposable volume first')
    validate_volume(current)
    with connect() as connection:
        system = connection.system_service()
        dc, cluster, hosts = topology(system)
        domains = system.storage_domains_service()
        found = domains.list(search='name=' + VOLUME)
        domain = found[0] if found else domains.add(types.StorageDomain(name=VOLUME,
            description='Disposable replica-three Gluster VM compatibility volume',
            type=types.StorageDomainType.DATA, host=types.Host(id=sorted(hosts,key=lambda h:h.name)[0].id),
            storage=types.HostStorage(type=types.StorageType.GLUSTERFS, vfs_type='glusterfs',
                address='172.31.242.21', path='/' + VOLUME,
                mount_options='backup-volfile-servers=172.31.242.22:172.31.242.23'), storage_format=types.StorageFormat.V5))
        actual = domains.storage_domain_service(domain.id).get()
        if actual.storage.type != types.StorageType.GLUSTERFS or actual.storage.address != '172.31.242.21' or actual.storage.path != '/' + VOLUME:
            raise RuntimeError('Existing test storage domain differs from requested definition')
        attached = system.data_centers_service().data_center_service(dc.id).storage_domains_service()
        if not any(item.id == domain.id for item in attached.list()):
            attached.add(types.StorageDomain(id=domain.id))
        service = attached.storage_domain_service(domain.id)
        if service.get().status.value in ('maintenance', 'inactive'):
            service.activate()
        wait(service.get, lambda d: d.status.value == 'active', 'test storage domain activation', 240)
        result = {'status': 'PASS', 'stage': 'disposable-storage-domain-active', 'id': domain.id,
                  'data_center_id': dc.id, 'cluster_id': cluster.id, 'name': VOLUME,
                  'backend': 'glusterfs', 'storage_addresses': ['172.31.242.21', '172.31.242.22', '172.31.242.23'],
                  'legacy_data_center_attached': False, 'production_modified': False}
        save('storage-domain.json', result)
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['create', 'attach'])
    args = parser.parse_args()
    guard()
    {'create': create, 'attach': attach}[args.action]()
