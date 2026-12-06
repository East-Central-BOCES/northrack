#!/usr/bin/env python3
"""Release the isolated installer at its verified pre-restore pause."""
import base64
import hashlib
import json
import shlex
import subprocess

from check_ha_bootstrap import CASE, HOST, fixture, guest, inspect
from cold_engine_recovery import DOMAIN as STANDALONE, engine, wait_off, witness
from compatibility_host import ssh
from engine_upgrade_lab import run


BACKUP_PATH = '/root/northrack-engine-rehearsal/ha-20261205/candidate-456.backup'
TARGET_BACKUP = '/root/northrack-native-ha/candidate-456.backup'
OVN_TASK = '/usr/share/ovirt-engine/ansible-runner-service-project/project/roles/ovirt-provider-ovn-driver/tasks/configure.yml'
ORIGINAL_SHA = '008e4cc4c0b15f70b1eaf34ceebe3691c6a8cfbb79e5a7beac71ba9db7bc4e86'
EXPECTED_PATCH = '407fb918758bcc3ebf0bcefacc0f5d911853a954a554ec69b72ec0a1e0eaaf09'


def main():
    address, lock = inspect()
    for number in (21, 22, 23):
        peer = f'172.31.241.{number}'
        resolved = run(*ssh(peer, 'getent ahostsv4 el9d.rehearsal.test'), timeout=15)
        if {line.split()[0] for line in resolved.stdout.splitlines() if line.strip()} != {HOST}:
            raise RuntimeError(f'Gluster peer {peer} did not resolve the expected el9d address')
    fixture('ip -4 rule del priority 22000 to 192.168.222.1/32 lookup 222')
    fixture('ip -4 route del 192.168.222.1/32 via 172.31.241.1 dev eth0 onlink table 222')
    material = json.loads((CASE / 'recovery-material.json').read_text())
    retained = json.loads((CASE / 'offhost-verified.json').read_text())
    digest = material['backup_sha256']
    if retained.get('backup_sha256') != digest:
        raise RuntimeError('Off-host candidate backup verification is required')
    backup = subprocess.check_output(engine('sudo -n cat ' + BACKUP_PATH), timeout=90)
    if hashlib.sha256(backup).hexdigest() != digest:
        raise RuntimeError('Candidate backup hash differs from the verified recovery point')

    hosts = ('172.31.241.21 el9a.rehearsal.test el9a', '172.31.241.22 el9b.rehearsal.test el9b',
             '172.31.241.23 el9c.rehearsal.test el9c', '172.31.241.31 el8a.rehearsal.test el8a')
    guest(address, 'cat >> /etc/hosts', data='\n'.join(hosts) + '\n')
    original = guest(address, 'cat ' + OVN_TASK)
    if hashlib.sha256(original.encode()).hexdigest() != ORIGINAL_SHA:
        raise RuntimeError('Unexpected source OVN task in the appliance')
    patched = run(*engine('sudo -n cat ' + OVN_TASK), timeout=30).stdout
    if hashlib.sha256(patched.encode()).hexdigest() != EXPECTED_PATCH:
        raise RuntimeError('OVN correction differs from the tested candidate')
    guest(address, 'cp --preserve=all ' + OVN_TASK + ' /root/ovn-configure-original.yml && cat > ' + OVN_TASK,
          data=patched)

    # Explicit scope for the fourth, non-brick peer if oVirt probes it when
    # adding the deployment host to the existing Gluster-enabled cluster.
    for number in (21, 22, 23):
        for source, target in ((24, number), (number, 24)):
            rule = (f'rule family="ipv4" source address="172.31.241.{source}/32" '
                    f'destination address="172.31.241.{target}/32" port port="24007" protocol="tcp" accept')
            run(*ssh(f'172.31.241.{target}', 'sudo -n firewall-cmd --zone=public '
                     + ('--permanent ' if target == 24 else '') + '--add-rich-rule=' + shlex.quote(rule)), timeout=30)

    subprocess.run(ssh(HOST, 'sudo -n /bin/bash -c ' + shlex.quote('umask 077; base64 -d > ' + TARGET_BACKUP)),
                   input=base64.b64encode(backup), check=True, timeout=90)
    if fixture('sha256sum ' + TARGET_BACKUP).split()[0] != digest:
        raise RuntimeError('Staged backup hash mismatch')

    before = witness()
    run('virsh', 'shutdown', STANDALONE)
    wait_off()
    try:
        after = witness()
        if after != before:
            raise RuntimeError('Workload changed before the restore was released')
    except Exception:
        # The paused installer still cannot restore the staged backup.
        fixture('test -f ' + shlex.quote(lock))
        run('virsh', 'start', STANDALONE)
        raise
    fixture('rm -- ' + shlex.quote(lock))
    result = {'status': 'RELEASED', 'backup_sha256': digest, 'workload_witness': after,
              'standalone_engine_stopped': True, 'bootstrap_address': address}
    (CASE / 'ha-restore-release.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
