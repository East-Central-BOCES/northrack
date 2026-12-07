#!/usr/bin/env python3
"""Restore and verify the original backup on the quarantined old Engine."""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET


ROOT = Path('/root/northrack-rollback44')
BACKUP_SHA = '984feccca239fddf7b7dbb2c7fc99925f6fce61d3c15417e1a7b0e716ad74002'
CA_SHA = 'ab8e17304b8182c3669eb08e1379fc53251217595a60183bedaca7dbe989d7ea'
FQDN = 'ovirt-mgr.ecboces.org'
ADDRESS = '172.31.243.10'
VERSION = '4.4.8.6-1.el8'


def command(*args):
    return subprocess.check_output(args, universal_newlines=True, timeout=25).strip()


def guard():
    if os.geteuid() or socket.getfqdn() != FQDN or socket.gethostbyname(FQDN) != ADDRESS:
        raise SystemExit('Expected the isolated rollback Engine identity')
    os.umask(0o077)
    interfaces = [i for i in json.loads(command('ip', '-j', 'address')) if i['ifname'] != 'lo']
    if len(interfaces) != 1 or interfaces[0].get('address') != '52:54:00:ec:44:10':
        raise RuntimeError('Unexpected rollback NIC')
    if [a['local'] for a in interfaces[0]['addr_info'] if a['family'] == 'inet'] != [ADDRESS]:
        raise RuntimeError('Unexpected rollback address')
    for family in ('-4', '-6'):
        if command('ip', family, 'route', 'show', 'default'):
            raise RuntimeError('Rollback Engine must have no default route')
    if any(line.split('#', 1)[0].strip().startswith('nameserver')
           for line in Path('/etc/resolv.conf').read_text().splitlines()):
        raise RuntimeError('Rollback Engine must have no DNS resolver')
    for host, port in [('10.11.0.150', 443), ('10.10.10.162', 5240), ('10.10.42.33', 24007),
                       ('172.31.241.10', 443), ('172.31.243.1', 22), ('1.1.1.1', 443)]:
        try:
            with socket.create_connection((host, port), timeout=1):
                pass
        except OSError:
            continue
        raise RuntimeError('Unexpected connection outside rollback quarantine: ' + host)


def verify_build():
    if command('rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine') != VERSION:
        raise RuntimeError('Unexpected installed Engine version')
    if command('rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine-setup') != VERSION:
        raise RuntimeError('Unexpected installed Engine setup version')
    if command('getenforce') != 'Enforcing':
        raise RuntimeError('Expected SELinux enforcement')


def require_masked():
    service = subprocess.run(['systemctl', 'is-enabled', 'ovirt-engine'], stdout=subprocess.PIPE,
                             universal_newlines=True, timeout=25)
    if service.stdout.strip() != 'masked':
        raise RuntimeError('Expected the appliance Engine service to be masked')


def private_run(name, args, timeout=600):
    with (ROOT / (name + '.log')).open('xb') as output:
        subprocess.run(args, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                       check=True, timeout=timeout)


def install_engine():
    if Path('/etc/ovirt-engine/engine.conf.d/10-setup-database.conf').exists():
        raise RuntimeError('Expected an unconfigured appliance')
    require_masked()
    expected_source = 'ovirt-engine-' + VERSION + '.src.rpm'
    available = {}
    manifest = (ROOT / 'SHA256SUMS').read_text().splitlines()
    for line in manifest:
        digest, name = line.split('  ', 1)
        if not re.fullmatch(r'packages/(?:python3-)?ovirt-engine[-a-z0-9.]+\.rpm', name):
            continue
        path = ROOT / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError('Package checksum mismatch: ' + name)
        rpm_name, source = command('rpm', '-qp', '--qf', '%{NAME} %{SOURCERPM}', str(path)).split()
        if source == expected_source:
            available[rpm_name] = path

    def core_packages():
        inventory = command('rpm', '-qa', '--qf', '%{NAME} %{SOURCERPM}\n').splitlines()
        return {name: source for name, source in (line.split() for line in inventory)
                if re.fullmatch(r'ovirt-engine-4\.4\.[0-9.]+-[^ ]+\.src\.rpm', source)}

    current = core_packages()
    if 'ovirt-engine' not in current or 'ovirt-engine-setup' not in current or set(current) - set(available):
        raise RuntimeError('Retained 4.4.8.6 RPMs do not cover the installed Engine package set: '
                           + ', '.join(sorted(set(current) - set(available))))
    if set(current.values()) != {expected_source}:
        key = ROOT / 'publisher.key'
        fingerprint = command('gpg', '--batch', '--with-colons', '--show-keys', str(key))
        if '31A5D7837FAD7CB286CD3469AB8C4F9DFE590CB7' not in fingerprint:
            raise RuntimeError('Unexpected publisher key')
        subprocess.run(['rpmkeys', '--import', str(key)], check=True, timeout=25)
        args = ['dnf', '-y', '--disablerepo=*', '--disableplugin=versionlock', '--setopt=localpkg_gpgcheck=1',
                '--setopt=install_weak_deps=False', 'install']
        private_run('install-engine', args + [str(available[name]) for name in sorted(current)], 900)
    verify_build()
    if set(core_packages().values()) != {expected_source}:
        raise RuntimeError('Installed Engine subpackages contain mixed source builds')
    result = {'status': 'PASS', 'stage': 'unconfigured-rollback-appliance', 'version': VERSION,
              'engine_core_packages': len(current), 'release': command('cat', '/etc/centos-release'),
              'kernel': command('uname', '-r'),
              'postgresql': command('rpm', '-q', 'postgresql-server'),
              'dwh': command('rpm', '-q', 'ovirt-engine-dwh')}
    (ROOT / 'installed.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


def database_ids(table, column):
    args = ['/usr/share/ovirt-engine/dbscripts/engine-psql.sh', '-XAt', '-c',
            'SELECT ' + column + ' FROM ' + table + ';']
    output = subprocess.check_output(args, env={**os.environ, 'PGOPTIONS': '-c default_transaction_read_only=on'},
                                     universal_newlines=True, timeout=25)
    return sorted(output.splitlines())


def backup_inventory():
    return {name: database_ids(table, column) for name, table, column in (
        ('configurations', 'vm_static', 'vm_guid'), ('hosts', 'vds_static', 'vds_id'),
        ('storagedomains', 'storage_domain_static', 'id'))}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        return None


def verify_api():
    guard()
    verify_build()
    ca = Path('/etc/pki/ovirt-engine/ca.pem')
    if hashlib.sha256(ca.read_bytes()).hexdigest() != CA_SHA:
        raise RuntimeError('The restored CA certificate differs from the baseline')
    credentials = base64.b64encode(('admin@internal:' + (ROOT / 'admin').read_text().strip()).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
                                         urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(ca))))

    def request(path):
        req = urllib.request.Request('https://' + FQDN + '/ovirt-engine/api' + path,
                                     headers={'Authorization': 'Basic ' + credentials, 'Accept': 'application/xml'})
        with opener.open(req, timeout=20) as response:
            return ET.fromstring(response.read())

    deadline = time.monotonic() + 180
    while True:
        try:
            api = request('')
            break
        except (urllib.error.URLError, socket.timeout, http.client.RemoteDisconnected) as error:
            if time.monotonic() >= deadline:
                raise
            if isinstance(error, urllib.error.HTTPError) and error.code not in (502, 503, 504):
                raise
            if isinstance(getattr(error, 'reason', None), ssl.SSLError):
                raise
            time.sleep(5)
    version = next(node for node in api.iter() if node.tag.rsplit('}', 1)[-1] == 'version')
    details = {**version.attrib, **{node.tag.rsplit('}', 1)[-1]: node.text for node in version}}
    if details.get('full_version') != VERSION:
        raise RuntimeError('Unexpected authenticated API version: ' + str(details))
    inventory = {'configurations': []}
    counts = {}
    for collection, element in [('vms', 'vm'), ('templates', 'template'), ('instancetypes', 'instance_type'),
                                ('hosts', 'host'), ('storagedomains', 'storage_domain')]:
        entries = sorted(item.get('id') for item in request('/' + collection + '?max=1000').findall(element))
        counts[collection] = len(entries)
        if collection in ('hosts', 'storagedomains'):
            inventory[collection] = entries
        else:
            inventory['configurations'].extend(entries)
    inventory['configurations'].sort()
    if inventory != json.loads((ROOT / 'restored-inventory.json').read_text()):
        raise RuntimeError('API identities differ from the restored configuration database')
    if counts != {'vms': 19, 'templates': 2, 'instancetypes': 5, 'hosts': 3, 'storagedomains': 7}:
        raise RuntimeError('Unexpected inventory from the retained production backup')
    return {'status': 'PASS', 'version': VERSION, 'api_version': details, 'ca_sha256': CA_SHA,
            'identity_sets_match': True, 'counts': counts,
            'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip()}


def restore():
    verify_build()
    marker = ROOT / 'restored-inventory.json'
    backup = ROOT / 'engine.backup'
    if marker.exists() or Path('/etc/ovirt-engine/engine.conf.d/10-setup-database.conf').exists():
        raise RuntimeError('Previous setup or restore detected')
    require_masked()
    if backup.is_symlink() or backup.stat().st_uid != 0 or backup.stat().st_mode & 0o077:
        raise RuntimeError('Expected a private original Engine backup')
    if hashlib.sha256(backup.read_bytes()).hexdigest() != BACKUP_SHA:
        raise RuntimeError('Original production backup checksum mismatch')
    started = time.monotonic()
    for mode, flags in [('verify', []), ('restore', ['--scope=all', '--provision-all-databases', '--restore-permissions'])]:
        private_run(mode, ['engine-backup', '--mode=' + mode, '--file=' + str(backup),
                           '--log=' + str(ROOT / ('engine-backup-' + mode + '.log'))] + flags)
    marker.write_text(json.dumps(backup_inventory()) + '\n')
    guard()
    answers = ROOT / 'setup.conf'
    answers.write_text('[environment:default]\nOVESETUP_PKI/renew=bool:True\n')
    subprocess.run(['systemctl', 'unmask', 'ovirt-engine'], check=True)
    private_run('setup', ['engine-setup', '--offline', '--accept-defaults', '--config-append=' + str(answers)], 1200)
    password = ROOT / 'admin'
    password.write_text('Nr44!' + secrets.token_urlsafe(32) + '\n')
    expiry = (datetime.now(timezone.utc) + timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%SZ')
    private_run('lab-admin', ['ovirt-aaa-jdbc-tool', 'user', 'password-reset', 'admin',
                              '--password=file:' + str(password), '--password-valid-to=' + expiry])
    private_run('lab-admin-unlock', ['ovirt-aaa-jdbc-tool', 'user', 'unlock', 'admin'])
    return record_restored_engine(started)


def record_restored_engine(started=None):
    if 'Execution of setup completed successfully' not in (ROOT / 'setup.log').read_text():
        raise RuntimeError('A completed native Engine setup is required')
    result = verify_api()
    result['backup_sha256'] = BACKUP_SHA
    if started is not None:
        result['elapsed_seconds'] = round(time.monotonic() - started, 1)
    (ROOT / 'pre-reboot.json').write_text(json.dumps(result, indent=2) + '\n')
    return result


if __name__ == '__main__':
    guard()
    action = sys.argv[1]
    if action == 'guard':
        print('Rollback isolation passed')
    elif action == 'install':
        install_engine()
    elif action == 'restore':
        print(json.dumps(restore()))
    elif action == 'verify-restored':
        if (ROOT / 'pre-reboot.json').exists():
            raise RuntimeError('Pre-reboot verification already recorded')
        print(json.dumps(record_restored_engine()))
    elif action == 'verify-reboot':
        result = verify_api()
        previous = json.loads((ROOT / 'pre-reboot.json').read_text())
        if result['boot_id'] == previous['boot_id']:
            raise RuntimeError('Power-cycle evidence is missing')
        (ROOT / 'post-reboot.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result))
    else:
        raise SystemExit('Expected guard, install, restore, verify-restored or verify-reboot')
