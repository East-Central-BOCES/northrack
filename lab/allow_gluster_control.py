#!/usr/bin/env python3
"""Test a peer-only management RPC exception on the isolated EL9 fixtures."""
import json
import os
import shlex
import socket
import subprocess

from restore_engine_backup import PRIVATE, isolation


def main():
    if os.geteuid():
        raise SystemExit('Run as root in the isolated Engine')
    os.umask(0o077)
    isolation()
    hosts = [('el9a.rehearsal.test', '172.31.241.21', '172.31.241.22'),
             ('el9b.rehearsal.test', '172.31.241.22', '172.31.241.21')]
    prepared = []
    for name, address, peer in hosts:
        if socket.gethostbyname(name) != address:
            raise SystemExit('Fixture DNS resolves outside its assigned lab address')
        ssh = ['ssh', '-n', '-i', '/etc/pki/ovirt-engine/keys/engine_id_rsa',
               '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes',
               '-o', 'UserKnownHostsFile=' + str(PRIVATE / 'compat-known-hosts'), 'root@' + name]
        # Validate the SSH target before modifying only this runtime firewall rule.
        actual = subprocess.check_output([*ssh, 'hostname -f'], text=True).strip()
        if actual != name:
            raise SystemExit('Unexpected fixture identity')
        rule = 'rule family="ipv4" source address="' + peer + '/32" destination address="' + address + '/32" port port="24007" protocol="tcp" accept'
        prepared.append((name, ssh, rule))
    results = []
    for name, ssh, rule in prepared:
        subprocess.run([*ssh, 'firewall-cmd --zone=public --add-rich-rule=' + shlex.quote(rule)], check=True)
        result = subprocess.run([*ssh, 'firewall-cmd --zone=public --query-service=glusterfs'], capture_output=True, text=True)
        if result.returncode != 1 or result.stdout.strip() != 'no':
            raise SystemExit('Broad public Gluster service must remain disabled')
        results.append({'host': name, 'rule': rule, 'runtime_only': True,
                        'public_gluster_service_enabled': False})
    receipt = {'stage': 'lab-only-gluster-control-exception', 'rules': results,
               'production_policy_approved': False, 'brick_ports_opened_on_management': False}
    (PRIVATE / 'gluster-control-test.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt), flush=True)


if __name__ == '__main__':
    main()
