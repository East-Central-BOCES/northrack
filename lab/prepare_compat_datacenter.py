#!/usr/bin/env python3
"""Move only empty EL9 lab registrations into a separate storage-test data center."""
import json
import ovirtsdk4.types as types
from compat_runtime import guard, connect, ssh, save, wait, DC_NAME, CLUSTER_NAME


def main():
    guard()
    for name in ('el9a', 'el9b'):
        if ssh(name, 'hostname -f').stdout.strip() != name + '.rehearsal.test':
            raise RuntimeError('Unexpected fixture hostname')
        volumes = ssh(name, 'gluster --xml volume list').stdout
        import xml.etree.ElementTree as ET
        if ET.fromstring(volumes).findtext('./volList/count') != '0':
            raise RuntimeError('Host move requires an empty Gluster pool')
    with connect() as connection:
        system = connection.system_service()
        clusters, centers, hosts = system.clusters_service(), system.data_centers_service(), system.hosts_service()
        old = clusters.list(search='name=nr-compat-el9')
        if len(old) != 1 or system.vms_service().list(search='cluster=nr-compat-el9'):
            raise RuntimeError('Original lab cluster must exist and have no VMs')
        if centers.data_center_service(old[0].data_center.id).storage_domains_service().list():
            raise RuntimeError('Original lab data center already has storage domains')
        known = {h.name: h for h in hosts.list() if h.name in ('nr-compat-el9a', 'nr-compat-el9b')}
        if len(known) != 2:
            raise RuntimeError('Expected exactly the two known EL9 fixtures')
        dc = centers.list(search='name=' + DC_NAME)
        dc = dc[0] if dc else centers.add(types.DataCenter(name=DC_NAME, local=False,
            description='Isolated replica-three VM lifecycle test storage', version=types.Version(major=4, minor=7)))
        found = clusters.list(search='name=' + CLUSTER_NAME)
        cluster = found[0] if found else clusters.add(types.Cluster(name=CLUSTER_NAME,
            description='Disposable EL9 workload fixtures; Gluster enabled at explicit pool setup',
            data_center=types.DataCenter(id=dc.id), cpu=types.Cpu(type='Intel Haswell Family', architecture=types.Architecture.X86_64),
            version=types.Version(major=4, minor=7), switch_type=types.SwitchType.LEGACY,
            firewall_type=types.FirewallType.FIREWALLD, virt_service=True, gluster_service=False))
        if cluster.data_center.id != dc.id or cluster.version.minor != 7:
            raise RuntimeError('Existing workload cluster differs from expected topology')
        # No volumes exist. Disable automatic peering during this registration-only move.
        if old[0].gluster_service:
            clusters.cluster_service(old[0].id).update(types.Cluster(gluster_service=False))
        results = []
        for name, host in sorted(known.items()):
            if host.address != name.removeprefix('nr-compat-') + '.rehearsal.test':
                raise RuntimeError('Unexpected host address')
            service = hosts.host_service(host.id)
            actual = service.get()
            if actual.cluster.id != cluster.id:
                if actual.cluster.id != old[0].id:
                    raise RuntimeError('Fixture is in an unexpected cluster')
                if actual.status.value != 'maintenance':
                    service.deactivate()
                wait(service.get, lambda h: h.status.value == 'maintenance', 'empty fixture maintenance')
                service.update(types.Host(cluster=types.Cluster(id=cluster.id)))
            if service.get().status.value != 'up':
                service.activate()
            wait(service.get, lambda h: h.status.value == 'up', 'moved fixture activation')
            results.append({'name': name, 'id': host.id, 'cluster_id': cluster.id, 'status': 'up'})
        result = {'status': 'PASS', 'stage': 'separate-workload-datacenter', 'data_center_id': dc.id,
                  'cluster_id': cluster.id, 'hosts': results, 'legacy_cluster_moved': False,
                  'storage_domains_created': False, 'production_modified': False}
        save('datacenter.json', result)
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
