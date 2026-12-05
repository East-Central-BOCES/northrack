#!/usr/bin/env python3
"""Enroll only the named compatibility fixtures in the quarantined Engine."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import ovirtsdk4
import ovirtsdk4.types as types
import yaml
from restore_engine_backup import PRIVATE, isolation

NODES = {'el9a': 21, 'el9b': 22, 'el9c': 23, 'el8a': 31}
MANIFEST = '3752793e6745b1ada9cc092831934556f0cfd65338dcf40d2b70ec87270a6edd'
LEGACY_MANIFEST = '86e3c6738b39baa7003fc722a92ac514ddbb050c3105ae2848a97b3e2d66267a'


def main(name, reinstall=False, workload=False):
    if os.geteuid():
        raise SystemExit('Run as root in the isolated restored Engine')
    os.umask(0o077)
    isolation()
    legacy = name == 'el8a'
    if workload and legacy:
        raise SystemExit('The legacy fixture stays outside the workload data center')
    expected_manifest = LEGACY_MANIFEST if legacy else MANIFEST
    expected_vdsm = 'vdsm-4.40.80.6-1.el8.x86_64' if legacy else 'vdsm-4.50.6.1-1.el9.x86_64'
    cluster_name = 'nr-compat-workload' if workload else ('nr-compat-el8' if legacy else 'nr-compat-el9')
    center_name = 'nr-compat-workload' if workload else 'nr-compat'
    minor = 6 if legacy else 7
    fqdn = name + '.rehearsal.test'
    address = f'172.31.241.{NODES[name]}'
    hosts_file = Path('/etc/hosts')
    existing = hosts_file.read_text()
    for hostname, number in NODES.items():
        entry = f'172.31.241.{number} {hostname}.rehearsal.test {hostname}'
        if hostname + '.rehearsal.test' not in existing:
            with hosts_file.open('a') as stream:
                stream.write(entry + '\n')
    if socket.gethostbyname(fqdn) != address:
        raise SystemExit('Fixture hostname resolves outside its assigned isolated address')
    ssh = ['ssh', '-i', '/etc/pki/ovirt-engine/keys/engine_id_rsa', '-o', 'BatchMode=yes',
           '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=accept-new',
           '-o', 'UserKnownHostsFile=' + str(PRIVATE / 'compat-known-hosts'), 'root@' + fqdn]
    result = subprocess.run([*ssh, 'cat /var/lib/northrack/compatibility-ready.json'],
                            capture_output=True, text=True, check=True)
    ready = json.loads(result.stdout)
    if (ready['name'] != name or ready['status'] != 'PASS' or ready['manifest_sha256'] != expected_manifest
            or ready['vdsm'] != expected_vdsm):
        raise SystemExit('Fixture is not prepared with the promoted host release')
    # Only this fresh lab cluster receives the storage-zone post-deploy hook.
    hook = Path('/etc/ovirt-engine/ansible/ovirt-host-deploy-post-tasks.yml')
    tasks = [{'name': 'Retain isolated compatibility storage firewall boundary',
              'when': "host_deploy_cluster_name | default('') in ['nr-compat-el9', 'nr-compat-workload']",
              'block': [
                  {'name': 'Allow Gluster on storage', 'ansible.posix.firewalld':
                   {'zone': 'storage', 'service': 'glusterfs', 'state': 'enabled', 'permanent': True, 'immediate': True}},
                  {'name': 'Keep Gluster closed on management', 'ansible.posix.firewalld':
                   {'zone': 'public', 'service': 'glusterfs', 'state': 'disabled', 'permanent': True, 'immediate': True}}]}]
    content = yaml.safe_dump(tasks, sort_keys=False)
    old_tasks = [{**tasks[0], 'when': "host_deploy_cluster_name | default('') == 'nr-compat-el9'"}]
    if hook.exists() and hook.read_text() not in (content, yaml.safe_dump(old_tasks, sort_keys=False)):
        raise SystemExit('An existing deployment hook requires review before replacement')
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.parent.chmod(0o755)
    hook.write_text(content)
    hook.chmod(0o644)
    connection = ovirtsdk4.Connection(url='https://ovirt-mgr.ecboces.org/ovirt-engine/api',
        username='admin@internal', password=(PRIVATE / 'clone-admin-password').read_text().strip(),
        ca_file='/etc/pki/ovirt-engine/ca.pem', insecure=False, timeout=120, debug=False)
    with connection:
        system = connection.system_service()
        level = next(item for item in system.cluster_levels_service().list() if item.id == '4.' + str(minor))
        cpu_name = 'Intel Haswell Family'
        if cpu_name not in {item.name for item in level.cpu_types}:
            raise SystemExit('Engine does not advertise the fixture CPU family at the selected level')
        centers = system.data_centers_service()
        found = centers.list(search='name=' + center_name)
        dc = found[0] if found else centers.add(types.DataCenter(name=center_name,
            description='Isolated old/new host compatibility rehearsal', local=False,
            version=types.Version(major=4, minor=7 if workload else 6)))
        clusters = system.clusters_service()
        found = clusters.list(search='name=' + cluster_name)
        cluster = found[0] if found else clusters.add(types.Cluster(name=cluster_name,
            description='Disposable VDSM compatibility hosts', data_center=types.DataCenter(id=dc.id),
            cpu=types.Cpu(type=cpu_name, architecture=types.Architecture.X86_64),
            version=types.Version(major=4, minor=minor), switch_type=types.SwitchType.LEGACY,
            firewall_type=types.FirewallType.FIREWALLD, virt_service=True, gluster_service=not workload))
        if cluster.data_center.id != dc.id or cluster.cpu.type != cpu_name or cluster.version.minor != minor:
            raise SystemExit('Lab cluster has an unexpected data center, CPU or compatibility level')
        hosts = system.hosts_service()
        found = hosts.list(search='name=nr-compat-' + name)
        if found:
            host = found[0]
            if host.address != fqdn or host.cluster.id != cluster.id:
                raise SystemExit('Existing host does not match the fixture')
            if reinstall:
                if host.status.value not in ('install_failed', 'maintenance'):
                    raise SystemExit('Explicit reinstall requires a stopped or failed fixture')
                hosts.host_service(host.id).install(activate=True, deploy_hosted_engine=False, reboot=False,
                    ssh=types.Ssh(authentication_method=types.SshAuthenticationMethod.PUBLICKEY,
                                  user=types.User(user_name='root')))
        else:
            host = hosts.add(types.Host(name='nr-compat-' + name, address=fqdn,
                cluster=types.Cluster(id=cluster.id),
                ssh=types.Ssh(authentication_method=types.SshAuthenticationMethod.PUBLICKEY,
                              user=types.User(user_name='root')),
                power_management=types.PowerManagement(enabled=False)),
                deploy_hosted_engine=False, reboot=False, activate=True)
        deadline = time.monotonic() + 900
        last = None
        while time.monotonic() < deadline:
            actual = hosts.host_service(host.id).get()
            status = actual.status.value
            if status != last:
                print(json.dumps({'fixture': name, 'host_status': status}), flush=True)
                last = status
            if status == 'up':
                result = {'status': 'PASS', 'stage': 'host-enrolled-up', 'fixture': name,
                          'engine': '4.5.6-1.el9', 'host_address': fqdn, 'host_id': host.id,
                          'cluster_id': cluster.id, 'cluster_version': '4.' + str(minor),
                          'cpu_profile': cpu_name,
                          'sustained_readiness_pending': True,
                          'gluster_peer_membership_verified': False,
                          'expected_vdsm': ready['vdsm'], 'old_host_coexistence_pending': True}
                (PRIVATE / (name + '-enrollment.json')).write_text(json.dumps(result, indent=2) + '\n')
                print(json.dumps(result), flush=True)
                return
            if status in ('install_failed', 'non_operational'):
                raise SystemExit('Fixture host deployment failed; inspect the private deployment log')
            time.sleep(5)
        raise SystemExit('Bounded enrollment wait expired; state retained')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name', choices=NODES)
    parser.add_argument('--reinstall', action='store_true')
    parser.add_argument('--workload-cluster', action='store_true')
    args = parser.parse_args()
    main(args.name, args.reinstall, args.workload_cluster)
