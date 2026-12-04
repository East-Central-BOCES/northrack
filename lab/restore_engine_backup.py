#!/usr/bin/env python3
"""Restore the approved backup only inside the quarantined rehearsal guest."""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import time


PRIVATE = Path('/root/northrack-engine-rehearsal')
BACKUP_SHA = '984feccca239fddf7b7dbb2c7fc99925f6fce61d3c15417e1a7b0e716ad74002'


def isolation():
    if socket.gethostname() not in ('ovirt-mgr', 'ovirt-mgr.ecboces.org'):
        raise ValueError('Unexpected rehearsal hostname')
    if socket.gethostbyname('ovirt-mgr.ecboces.org') != '172.31.241.10':
        raise ValueError('Engine name must resolve only to the isolated address')
    interfaces = json.loads(subprocess.check_output(['ip', '-j', 'address'], text=True))
    data = [i for i in interfaces if i['ifname'] != 'lo']
    if len(data) != 1 or data[0].get('address') != '52:54:00:ec:45:11':
        raise ValueError('Unexpected restore guest NIC')
    ipv4 = [a['local'] for a in data[0]['addr_info'] if a['family'] == 'inet']
    if ipv4 != ['172.31.241.10']:
        raise ValueError('Unexpected restore guest IPv4 address')
    for family in ('-4', '-6'):
        if json.loads(subprocess.check_output(['ip', '-j', family, 'route', 'show', 'default'], text=True)):
            raise ValueError('Restore guest must have no default route')
    if any(line.split('#', 1)[0].strip().startswith('nameserver')
           for line in Path('/etc/resolv.conf').read_text().splitlines()):
        raise ValueError('Restore guest must have no external DNS')
    for address, port in [('10.11.0.150', 443), ('10.10.10.162', 5240),
                          ('10.10.42.33', 24007), ('172.31.241.1', 22), ('1.1.1.1', 443)]:
        try:
            with socket.create_connection((address, port), timeout=2):
                pass
        except OSError:
            continue
        raise ValueError('Isolation probe unexpectedly connected to ' + address)


def main():
    if os.geteuid():
        raise SystemExit('Run as root inside the isolated rehearsal guest')
    os.umask(0o077)
    isolation()
    if subprocess.check_output(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine'], text=True) != '4.5.6-1.el9':
        raise SystemExit('Engine build is not the reviewed rehearsal release')
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'ovirt-engine']).returncode == 0:
        raise SystemExit('Engine must remain stopped before backup restoration')
    backup = PRIVATE / 'engine.backup'
    if (PRIVATE.is_symlink() or PRIVATE.stat().st_uid != 0 or PRIVATE.stat().st_mode & 0o077
            or backup.is_symlink() or not backup.is_file()
            or backup.stat().st_uid != 0 or backup.stat().st_mode & 0o077):
        raise SystemExit('Backup must be a private root-owned regular file')
    if hashlib.sha256(backup.read_bytes()).hexdigest() != BACKUP_SHA:
        raise SystemExit('Private backup checksum mismatch')
    if (PRIVATE / 'restore-status.json').exists() or Path('/etc/ovirt-engine/engine.conf.d/10-setup-database.conf').exists():
        raise SystemExit('Restore state already exists; inspect or roll back before retrying')
    started = time.monotonic()
    for stage, arguments in (
            ('verify', ['--mode=verify']),
            ('restore', ['--mode=restore', '--scope=all', '--provision-all-databases', '--restore-permissions'])):
        with (PRIVATE / (stage + '-output.log')).open('w') as stream:
            result = subprocess.run(['engine-backup', *arguments, '--file=' + str(backup),
                                     '--log=' + str(PRIVATE / (stage + '.log'))],
                                    stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
        if result.returncode:
            status = {'status': 'FAILED', 'stage': stage, 'exit_code': result.returncode,
                      'private_logs': str(PRIVATE), 'elapsed_seconds': round(time.monotonic() - started, 1)}
            (PRIVATE / 'restore-status.json').write_text(json.dumps(status, indent=2) + '\n')
            print(json.dumps(status))
            raise SystemExit(result.returncode)
    isolation()
    counts = {}
    for label, table in [('vms', 'vm_static'), ('hosts', 'vds_static'), ('storage_domains', 'storage_domain_static')]:
        counts[label] = int(subprocess.check_output([
            '/usr/share/ovirt-engine/dbscripts/engine-psql.sh', '-XAt', '-c', 'SELECT count(*) FROM ' + table + ';'],
            text=True, env={**os.environ, 'PGOPTIONS': '-c default_transaction_read_only=on'}).strip())
    status = {'status': 'PASS', 'stage': 'backup-restored', 'inventory': counts,
              'backup_sha256': BACKUP_SHA, 'engine_setup_pending': True,
              'elapsed_seconds': round(time.monotonic() - started, 1)}
    (PRIVATE / 'restore-status.json').write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status))


if __name__ == '__main__':
    main()
