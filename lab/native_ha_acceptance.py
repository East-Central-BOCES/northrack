#!/usr/bin/env python3
"""Check the first native HA host and enroll an idle replica as a second host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import ovirtsdk4
from ovirtsdk4 import types


PRIVATE = Path('/root/northrack-native-ha')
FQDN = 'ovirt-mgr.ecboces.org'
CA_SHA = 'ab8e17304b8182c3669eb08e1379fc53251217595a60183bedaca7dbe989d7ea'
WORKLOAD = '53592111-4254-415b-88fc-8193e23480b1'
CLUSTER = 'db1c6f17-8254-4aea-99cf-e22a301be893'
DATACENTER = '4ecdcfa9-f416-4c5b-ab79-fb615209bb61'
PRIMARY = 'nr-compat-el9d'
SECONDARY = 'nr-compat-el9b'
HOSTS = {PRIMARY, SECONDARY, 'nr-compat-el9a', 'nr-compat-el9c', 'nr-compat-el8a'}


def output(*args):
    return subprocess.check_output(args, text=True, timeout=25).strip()


def connect():
    if os.geteuid() or socket.gethostname() != 'el9d.rehearsal.test':
        raise SystemExit('Restricted to the isolated deployment fixture')
    os.umask(0o077)
    if socket.gethostbyname(FQDN) != '172.31.241.10':
        raise SystemExit('Expected the final quarantine Engine address')
    if any(json.loads(output('ip', '-j', family, 'route', 'show', 'default')) for family in ('-4', '-6')):
        raise SystemExit('Deployment fixture must remain isolated')
    ca = PRIVATE / 'expected-engine-ca.pem'
    if hashlib.sha256(ca.read_bytes()).hexdigest() != CA_SHA:
        raise SystemExit('Unexpected Engine trust anchor')
    return ovirtsdk4.Connection(url=f'https://{FQDN}/ovirt-engine/api', username='admin@internal',
                               password=(PRIVATE / 'engine-admin').read_text().strip(),
                               ca_file=str(ca), timeout=20)


def inspect(system):
    service = system.hosts_service()
    hosts = {host.name: service.host_service(host.id).get(headers={'All-Content': 'true'})
             for host in service.list() if host.name in HOSTS}
    if set(hosts) != HOSTS:
        raise RuntimeError('Expected all five rehearsal fixtures')
    vms = system.vms_service()
    hosted = [vm for vm in vms.list(search='name=HostedEngine') if vm.name == 'HostedEngine']
    workload = vms.vm_service(WORKLOAD).get()
    if len(hosted) != 1 or hosted[0].cluster.id != CLUSTER or workload.name != 'nr-compat-workload':
        raise RuntimeError('Unexpected hosted Engine or workload identity')
    domains = [domain for domain in system.storage_domains_service().list(search='name=nr-compat-ha')
               if domain.name == 'nr-compat-ha']
    if len(domains) != 1 or domains[0].storage.type.value != 'glusterfs':
        raise RuntimeError('Expected the native Gluster HA storage domain')
    attached = system.data_centers_service().data_center_service(DATACENTER).storage_domains_service()
    storage = attached.storage_domain_service(domains[0].id).get()
    return hosts, hosted[0], workload, storage


def status(hosts, engine, workload, storage):
    return {
        'hosts': {name: {'status': host.status.value,
                         'ha_configured': bool(host.hosted_engine and host.hosted_engine.configured)}
                  for name, host in hosts.items()},
        'hosted_engine': {'id': engine.id, 'status': engine.status.value,
                          'host_id': engine.host.id if engine.host else None},
        'workload': {'id': workload.id, 'status': workload.status.value,
                     'host_id': workload.host.id if workload.host else None},
        'ha_storage': {'id': storage.id, 'status': storage.status.value},
    }


def deploy_peer(system, hosts, engine, workload, storage):
    primary, secondary = hosts[PRIMARY], hosts[SECONDARY]
    if (not primary.hosted_engine or not primary.hosted_engine.configured or not primary.hosted_engine.active
            or primary.hosted_engine.global_maintenance or engine.status.value != 'up'
            or engine.host.id != primary.id or storage.status.value != 'active' or workload.status.value != 'up'):
        raise RuntimeError('First HA host, workload and storage must be healthy before adding the peer')
    if (secondary.cluster.id != CLUSTER or secondary.address != 'el9b.rehearsal.test'
            or secondary.status.value not in ('up', 'maintenance')
            or secondary.hosted_engine and secondary.hosted_engine.configured):
        raise RuntimeError('Unexpected secondary-host state')
    if any(vm.host and vm.host.id == secondary.id for vm in system.vms_service().list()):
        raise RuntimeError('The secondary fixture must be VM-free')
    service = system.hosts_service().host_service(secondary.id)
    if secondary.status.value == 'up':
        service.deactivate(async_=True)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if service.get().status.value == 'maintenance':
            break
        time.sleep(5)
    else:
        raise RuntimeError('Secondary host did not reach maintenance')
    service.install(activate=True, async_=True, deploy_hosted_engine=True, reboot=False,
                    ssh=types.Ssh(authentication_method=types.SshAuthenticationMethod.PUBLICKEY))
    print(json.dumps({'status': 'STARTED', 'host': SECONDARY, 'host_id': secondary.id}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('status', 'deploy-peer'))
    args = parser.parse_args()
    with connect() as connection:
        system = connection.system_service()
        topology = inspect(system)
        if args.action == 'status':
            print(json.dumps(status(*topology), indent=2))
        else:
            deploy_peer(system, *topology)


if __name__ == '__main__':
    main()
