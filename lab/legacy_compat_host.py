#!/usr/bin/env python3
"""Cold-copy the credential-free EL8 builder into the quarantined host lab."""
import argparse
import grp
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

import yaml
from engine_upgrade_lab import STATE, IMAGES, run
from engine_restore_vm import validate_network

DOMAIN = 'nr-compat-el8a'
ADDRESS = '172.31.241.31'


def ssh(address, command, accept=False):
    return ['ssh', '-i', str(STATE / 'operator'), '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
            '-o', 'StrictHostKeyChecking=' + ('accept-new' if accept else 'yes'),
            '-o', 'UserKnownHostsFile=' + str(STATE / 'known_hosts'), 'labadmin@' + address, command]


def create(manifest):
    validate_network(run('virsh', 'net-dumpxml', 'nr-engine-quarantine').stdout)
    guard = run('nft', 'list', 'table', 'inet', 'nr_engine_rehearsal').stdout
    for text in ('iifname "nrequar0" oifname != "nrequar0"', 'oifname "nrequar0" iifname != "nrequar0"'):
        if not any(text in line and line.rstrip().endswith('drop') for line in guard.splitlines()):
            raise SystemExit('Quarantine forwarding guard is missing')
    directory = IMAGES / DOMAIN
    if directory.exists() or DOMAIN in run('virsh', 'list', '--all', '--name').stdout.splitlines():
        raise SystemExit('Legacy fixture exists; inspect rather than replace it')
    installed = json.loads(run(*ssh('172.31.240.31',
        'sudo -n cat /var/lib/northrack-legacy-full-builder-installed.json')).stdout)
    if (installed['status'] != 'PASS' or installed['profile'] != 'full-host'
            or installed['manifest_sha256'] != manifest or not installed['services_masked_until_quarantine']):
        raise SystemExit('Full legacy builder installation has not passed')
    run(*ssh('172.31.240.31', 'sudo -n test ! -e /etc/pki/ovirt-engine/ca.pem && '
        'sudo -n grubby --set-default /boot/vmlinuz-4.18.0-305.7.1.el8_4.x86_64 && '
        'test "$(sudo -n grubby --default-kernel)" = /boot/vmlinuz-4.18.0-305.7.1.el8_4.x86_64 && '
        'sudo -n cloud-init clean --logs'))
    run('virsh', 'shutdown', 'nr-compat-el8-builder')
    deadline = time.monotonic() + 90
    while run('virsh', 'domstate', 'nr-compat-el8-builder').stdout.strip() != 'shut off':
        if time.monotonic() > deadline:
            raise SystemExit('Builder did not shut down; no copy made')
        time.sleep(2)
    directory.mkdir(mode=0o750)
    qemu = grp.getgrnam('qemu').gr_gid
    os.chown(directory, 0, qemu)
    os.chmod(directory, 0o750)
    disk = directory / 'os.qcow2'
    run('qemu-img', 'convert', '-f', 'qcow2', '-O', 'qcow2',
        str(IMAGES / 'nr-compat-el8-builder/os.qcow2'), str(disk))
    os.chown(disk, 0, qemu)
    os.chmod(disk, 0o660)
    engine_key = (STATE / 'engine-enrollment.pub').read_text().strip()
    if not engine_key.startswith(('ssh-rsa ', 'ssh-ed25519 ')) or '\n' in engine_key:
        raise SystemExit('Expected the copied Engine PUBLIC enrollment key')
    user = {'hostname': 'el8a', 'fqdn': 'el8a.rehearsal.test', 'manage_etc_hosts': False,
            'disable_root': False, 'ssh_pwauth': False,
            'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True, 'shell': '/bin/bash',
                       'sudo': ['ALL=(ALL) NOPASSWD:ALL'],
                       'ssh_authorized_keys': [(STATE / 'operator.pub').read_text().strip()]}],
            'write_files': [
                {'path': '/etc/hosts', 'permissions': '0644', 'content':
                 '127.0.0.1 localhost\n::1 localhost\n172.31.241.31 el8a.rehearsal.test el8a\n'
                 '172.31.241.10 ovirt-mgr.ecboces.org ovirt-mgr\n'},
                {'path': '/etc/resolv.conf', 'permissions': '0644', 'content': '# Offline legacy fixture\n'},
                {'path': '/etc/chrony.conf', 'permissions': '0644', 'content':
                 'server 172.31.241.1 iburst\nmakestep 1.0 3\nrtcsync\ndriftfile /var/lib/chrony/drift\n'},
                {'path': '/etc/ssh/sshd_config', 'permissions': '0600', 'content':
                 'PermitRootLogin no\nPubkeyAuthentication yes\nPasswordAuthentication no\n'
                 'ChallengeResponseAuthentication no\nUsePAM yes\n'
                 'Subsystem sftp /usr/libexec/openssh/sftp-server\n'
                 'Match User root Address 172.31.241.10\n    PermitRootLogin prohibit-password\n'},
                {'path': '/root/.ssh/authorized_keys', 'permissions': '0600', 'content':
                 'from="172.31.241.10",no-agent-forwarding,no-port-forwarding,no-X11-forwarding ' + engine_key + '\n'},
            ],
            'runcmd': [['restorecon', '-RF', '/root/.ssh', '/etc/ssh'], ['sshd', '-t'],
                       ['systemctl', 'reload', 'sshd'], ['systemctl', 'restart', 'chronyd'],
                       ['systemctl', 'unmask', 'vdsmd', 'supervdsmd', 'glusterd']]}
    # No default route, DHCP or DNS; original builder NIC is not reused.
    networking = {'version': 2, 'ethernets': {'eth0': {
        'match': {'macaddress': '52:54:00:ec:48:32'}, 'set-name': 'eth0',
        'dhcp4': False, 'dhcp6': False, 'addresses': [ADDRESS + '/24']}}}
    seed = directory / 'seed.iso'
    with tempfile.TemporaryDirectory(dir=STATE) as temporary:
        p = Path(temporary)
        (p / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(user))
        (p / 'meta-data').write_text('instance-id: nr-compat-el8a-20261204\n')
        (p / 'network-config').write_text(yaml.safe_dump(networking))
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=p)
    os.chown(seed, 0, qemu)
    os.chmod(seed, 0o440)
    run('restorecon', '-RF', str(directory))
    run('virt-install', '--connect', 'qemu:///system', '--name', DOMAIN, '--memory', '8192',
        '--vcpus', '4', '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky8',
        '--disk', f'path={disk},format=qcow2,bus=virtio', '--disk', f'path={seed},device=cdrom',
        '--network', 'network=nr-engine-quarantine,model=virtio,mac=52:54:00:ec:48:32',
        '--graphics', 'none', '--noautoconsole')
    (STATE / 'legacy-fixture-created.json').write_text(json.dumps({
        'domain': DOMAIN, 'address': ADDRESS, 'manifest_sha256': manifest,
        'source_builder_off': True, 'engine_coexistence_proven': False}, indent=2) + '\n')
    print('Legacy fixture created in quarantine; boot, isolation and enrollment remain checks.', flush=True)


def prepare(manifest):
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        result = subprocess.run(ssh(ADDRESS, 'sudo -n true', accept=True), capture_output=True)
        if result.returncode == 0:
            break
        time.sleep(5)
    else:
        raise SystemExit('Legacy fixture SSH did not become ready')
    run(*ssh(ADDRESS, 'sudo -n timeout 180 cloud-init status --wait'))
    run(*ssh(ADDRESS, 'sudo -n systemctl enable --now chronyd firewalld && sudo -n chronyc waitsync 30 0.5 0 1'))
    program = '''import hashlib, json, os, socket, subprocess
from pathlib import Path
os.umask(0o077)
def out(*args):
    return subprocess.check_output(args, universal_newlines=True).strip()
assert out('hostname', '-f') == 'el8a.rehearsal.test'
release = Path('/etc/os-release').read_text()
assert 'ID="rocky"' in release and 'VERSION_ID="8.4"' in release
assert out('uname', '-r') == '4.18.0-305.7.1.el8_4.x86_64'
assert json.loads(out('ip', '-j', '-4', 'route', 'show', 'default')) == []
assert not any(line.lstrip().startswith('nameserver') for line in Path('/etc/resolv.conf').read_text().splitlines())
assert out('getenforce') == 'Enforcing'
assert Path('/dev/kvm').is_char_device()
for address in ('10.10.10.162', '1.1.1.1'):
    try:
        connection = socket.create_connection((address, 443), timeout=2)
    except OSError:
        continue
    connection.close()
    raise SystemExit('Unexpected connection outside quarantine')
manifest = MANIFEST_LITERAL
installed = json.loads(Path('/var/lib/northrack-legacy-full-builder-installed.json').read_text())
assert installed['status'] == 'PASS' and installed['manifest_sha256'] == manifest
assert Path('/var/lib/northrack-legacy-host-packages/ACCEPTED').read_text().strip() == manifest
assert hashlib.sha256(Path('/var/lib/northrack-legacy-host-packages/manifest.json').read_bytes()).hexdigest() == manifest
vdsm = out('rpm', '-q', 'vdsm')
assert vdsm == 'vdsm-4.40.80.6-1.el8.x86_64'
# Enrollment must use the retained set exclusively.
repos = Path('/etc/yum.repos.d')
saved = Path('/var/lib/northrack-legacy-repositories-before-enrollment')
assert not saved.exists()
repos.rename(saved)
repos.mkdir(mode=0o755)
(repos / 'legacy-accepted.repo').write_text('[nr-retained]\\nname=Verified legacy fixture packages\\nbaseurl=file:///var/lib/northrack-legacy-host-packages/rpms\\nenabled=1\\ngpgcheck=1\\nskip_if_unavailable=0\\nmodule_hotfixes=1\\n')
receipt = {'name': 'el8a', 'status': 'PASS', 'vdsm': vdsm, 'manifest_sha256': manifest,
           'running_kernel': out('uname', '-r'), 'isolated': True, 'production_host_equivalence': 'core-versions-only'}
Path('/var/lib/northrack').mkdir(exist_ok=True)
Path('/var/lib/northrack/compatibility-ready.json').write_text(json.dumps(receipt, indent=2) + '\\n')
print(json.dumps(receipt))
'''.replace('MANIFEST_LITERAL', repr(manifest))
    result = run(*ssh(ADDRESS, "sudo -n /usr/libexec/platform-python - <<'NR_PYTHON'\n" + program + 'NR_PYTHON\n'))
    (STATE / 'el8a-ready.json').write_text(result.stdout)
    print(result.stdout, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True)
    args = parser.parse_args()
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32' or not re.fullmatch('[0-9a-f]{64}', args.manifest):
        raise SystemExit('Run as root on north32 with the reviewed full-host manifest')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    create(args.manifest)
    prepare(args.manifest)
