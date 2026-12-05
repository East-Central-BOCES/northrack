#!/usr/bin/env python3
"""Test a peer-only management RPC exception on the isolated EL9 fixtures."""
import argparse
import json
import os
import shlex
import socket
import subprocess

from restore_engine_backup import PRIVATE, isolation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--three-hosts', action='store_true')
    args = parser.parse_args()
    if os.geteuid():
        raise SystemExit('Run as root in the isolated Engine')
    os.umask(0o077)
    isolation()
    members = {'el9a': '172.31.241.21', 'el9b': '172.31.241.22'}
    if args.three_hosts:
        members['el9c'] = '172.31.241.23'
    hosts = [(name + '.rehearsal.test', address, peer) for name, address in members.items()
             for other, peer in members.items() if other != name]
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
    for name in members:
        command = "python3 - <<'NR_PY'\nfrom pathlib import Path\np=Path('/etc/hosts')\ns=p.read_text()\n"
        command += 'entries=' + repr([(address, name + '.rehearsal.test', name) for name, address in members.items()]) + '\n'
        command += "for address,fqdn,short in entries:\n    matching=[line.split() for line in s.splitlines() if fqdn in line.split('#',1)[0].split()[1:]]\n    if matching and any(row[0]!=address for row in matching): raise SystemExit('Conflicting fixture host mapping')\n    if not matching: s+=address+' '+fqdn+' '+short+'\\n'\nif s!=p.read_text(): p.write_text(s)\nNR_PY\n"
        ssh = next(item[1] for item in prepared if item[0] == name + '.rehearsal.test')
        subprocess.run([*ssh, command], check=True)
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
