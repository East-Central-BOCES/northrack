#!/usr/bin/env python3
"""Create and verify clean legacy HA hosts on the old Engine quarantine."""
import grp
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

import yaml

from engine_upgrade_lab import IMAGES, STATE, run


CASE = STATE / 'full-handoff'
BUILDER = 'nr-compat-el8-builder'
NETWORK = 'nr-engine-rollback44'
PREFIX = '172.31.243.'
ENGINE = PREFIX + '10'
DOMAIN = {number: 'nr-fullha-el8-' + str(number) for number in (21, 22, 23)}
BRICK = '/storage/oldha'
MOUNT = '/storage/oldha'
VOLUME = 'nr-fullha-old'
LEGACY_MANIFEST = '86e3c6738b39baa7003fc722a92ac514ddbb050c3105ae2848a97b3e2d66267a'


def virt(*args, timeout=30):
    return run('virsh', '-c', 'qemu:///system', *args, timeout=timeout).stdout.strip()


def remote(number, command, accept=False):
    return ['ssh', '-n', '-T', '-i', str(STATE / 'operator'),
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
            '-o', 'StrictHostKeyChecking=' + ('accept-new' if accept else 'yes'),
            '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'UserKnownHostsFile=' + str(CASE / 'known_hosts'),
            'labadmin@' + PREFIX + str(number), 'sudo -n ' + command]


def fixture(number, command, timeout=45):
    return run(*remote(number, command), timeout=timeout).stdout.strip()


def isolation():
    net = ET.fromstring(virt('net-dumpxml', NETWORK))
    if (net.find('forward') is not None or net.find('ip/dhcp') is not None
            or net.find('ip').get('address') != PREFIX + '1'
            or net.find('bridge').get('name') != 'nrrollback0'
            or net.find('dns').get('enable') != 'no'):
        raise RuntimeError('Expected the non-forwarding rollback bridge')
    rules = run('nft', 'list', 'table', 'inet', 'nr_engine_rollback44').stdout.splitlines()
    for pattern in ('iifname "nrrollback0"', 'oifname "nrrollback0"'):
        if not any(pattern in line and line.rstrip().endswith('drop') for line in rules):
            raise RuntimeError('Expected quarantine forwarding guards')
    for name in (BUILDER, 'nr-engine-rollback44'):
        if virt('domstate', name) != 'shut off':
            raise RuntimeError(name + ' must be powered off')


def cloud(number, mac, seed):
    local = DOMAIN[number]
    hosts = '127.0.0.1 localhost localhost.localdomain\n::1 localhost\n'
    hosts += f'{ENGINE} ovirt-mgr.ecboces.org ovirt-mgr\n'
    for index, name in DOMAIN.items():
        hosts += f'{PREFIX}{index} {name}.rehearsal.test {name}\n'
    root = {'hostname': local, 'fqdn': local + '.rehearsal.test', 'manage_etc_hosts': False,
            'disable_root': True, 'ssh_pwauth': False,
            'users': [{'name': 'labadmin', 'groups': ['wheel'], 'lock_passwd': True,
                       'sudo': ['ALL=(ALL) NOPASSWD:ALL'], 'shell': '/bin/bash',
                       'ssh_authorized_keys': [(STATE / 'operator.pub').read_text().strip()]}],
            'write_files': [
                {'path': '/etc/hosts', 'permissions': '0644', 'content': hosts},
                {'path': '/etc/resolv.conf', 'permissions': '0644', 'content': '# Isolated old HA rehearsal\n'},
                {'path': '/etc/chrony.conf', 'permissions': '0644',
                 'content': 'local stratum 10\nmakestep 1.0 3\nrtcsync\ndriftfile /var/lib/chrony/drift\n'},
                {'path': '/etc/ssh/sshd_config', 'permissions': '0600',
                 'content': 'PermitRootLogin no\nPubkeyAuthentication yes\nPasswordAuthentication no\n'
                            'ChallengeResponseAuthentication no\nUsePAM yes\n'
                            'Subsystem sftp /usr/libexec/openssh/sftp-server\n'}],
            'runcmd': [['restorecon', '-RF', '/etc/ssh'], ['sshd', '-t'],
                       ['systemctl', 'reload', 'sshd'], ['systemctl', 'restart', 'chronyd']]}
    nic = {'version': 2, 'ethernets': {'eth0': {
        'match': {'macaddress': mac}, 'set-name': 'eth0', 'dhcp4': False, 'dhcp6': False,
        'addresses': [PREFIX + str(number) + '/24']}}}
    with tempfile.TemporaryDirectory(dir=CASE) as temp:
        staging = Path(temp)
        (staging / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(root))
        (staging / 'meta-data').write_text('instance-id: nr-fullha-' + local + '\n')
        (staging / 'network-config').write_text(yaml.safe_dump(nic))
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=staging, timeout=60)


def create(number):
    local = DOMAIN[number]
    if local in virt('list', '--all', '--name').splitlines():
        raise RuntimeError('Previous fixture exists: ' + local)
    directory = IMAGES / local
    directory.mkdir(mode=0o750)
    qemu = grp.getgrnam('qemu').gr_gid
    os.chown(directory, 0, qemu)
    os.chmod(directory, 0o750)
    os_disk = directory / 'os.qcow2'
    data_disk = directory / 'brick.qcow2'
    seed = directory / 'seed.iso'
    run('qemu-img', 'convert', '-f', 'qcow2', '-O', 'qcow2',
        str(IMAGES / BUILDER / 'os.qcow2'), str(os_disk), timeout=600)
    run('virt-customize', '--no-network', '-a', str(os_disk),
        '--run-command', 'test ! -e /etc/pki/ovirt-engine/ca.pem && '
        'test ! -e /etc/ovirt-hosted-engine/hosted-engine.conf && '
        'cloud-init clean --logs && rm -f /etc/ssh/ssh_host_* && '
        'truncate -s 0 /etc/machine-id && ln -sf /etc/machine-id /var/lib/dbus/machine-id',
        env={**os.environ, 'LIBGUESTFS_BACKEND': 'direct'}, timeout=450)
    run('qemu-img', 'create', '-f', 'qcow2', str(data_disk), '128G' if number != 23 else '16G')
    mac = '52:54:00:ec:83:' + str(number)
    cloud(number, mac, seed)
    for artifact, mode in ((os_disk, 0o660), (data_disk, 0o660), (seed, 0o440)):
        os.chown(artifact, 0, qemu)
        os.chmod(artifact, mode)
    run('restorecon', '-RF', str(directory))
    run('virt-install', '--connect', 'qemu:///system', '--name', local,
        '--memory', '4096' if number == 23 else '12288', '--vcpus', '4',
        '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky8',
        '--disk', f'path={os_disk},format=qcow2,bus=virtio',
        '--disk', f'path={data_disk},format=qcow2,bus=virtio,serial=nrfullha-{number}-brick',
        '--disk', f'path={seed},device=cdrom',
        '--network', f'network={NETWORK},model=virtio,mac={mac}', '--graphics', 'none',
        '--noautoconsole', timeout=90)
    print(f'{local} started', flush=True)


def prepare(number):
    for _ in range(30):
        probe = subprocess.run(remote(number, 'true', accept=True), capture_output=True, timeout=12)
        if probe.returncode == 0:
            break
        time.sleep(5)
    else:
        raise RuntimeError('Fixture SSH was not reachable')
    fixture(number, 'timeout 100 cloud-init status --wait', 115)
    script = f'''set -euo pipefail
test "$(hostname -f)" = {DOMAIN[number]}.rehearsal.test
test "$(cat /sys/class/net/eth0/address)" = 52:54:00:ec:83:{number}
test "$(ip -4 -o addr show dev eth0 | awk '{{print $4}}')" = {PREFIX}{number}/24
test -z "$(ip -4 route show default)"
test -z "$(ip -6 route show default)"
test "$(getent ahostsv4 ovirt-mgr.ecboces.org | head -1 | awk '{{print $1}}')" = {ENGINE}
! grep -q '^[[:space:]]*nameserver' /etc/resolv.conf
test "$(getenforce)" = Enforcing
test -c /dev/kvm
test ! -e /etc/ovirt-hosted-engine/hosted-engine.conf
rpm -q vdsm glusterfs-server ovirt-hosted-engine-setup ovirt-hosted-engine-ha
dev=$(readlink -e /dev/disk/by-id/virtio-nrfullha-{number}-brick)
test "$dev" = /dev/vdb
test "$(lsblk -nro MOUNTPOINTS "$dev" | tr -d '[:space:]')" = ''
test -z "$(wipefs -n --noheadings "$dev")"
mkfs.xfs -q "$dev"
uuid=$(blkid -s UUID -o value "$dev")
test -n "$uuid"
mkdir -p {MOUNT}
printf 'UUID=%s {MOUNT} xfs defaults 0 0\n' "$uuid" >> /etc/fstab
mount {MOUNT}
test "$(findmnt -n -o UUID --mountpoint {MOUNT})" = "$uuid"
systemctl unmask glusterd
systemctl enable --now glusterd firewalld
zone=$(firewall-cmd --get-zone-of-interface=eth0)
test -n "$zone"
for service in glusterfs vdsm; do
 firewall-cmd --permanent --zone="$zone" --add-service="$service"
done
firewall-cmd --reload
'''
    print(fixture(number, 'bash -c ' + shlex.quote(script), 180), flush=True)


def storage():
    first = 21
    for number in (22, 23):
        fixture(first, f'gluster peer probe {PREFIX}{number}')
    for _ in range(25):
        status = [ET.fromstring(fixture(n, 'gluster --xml peer status')).findall('./peerStatus/peer')
                  for n in DOMAIN]
        if all(len(peers) == 2 and all(p.findtext('connected') == '1' for p in peers) for peers in status):
            break
        time.sleep(3)
    else:
        raise RuntimeError('Old HA peers failed to converge')
    for number in DOMAIN:
        fixture(number, f'install -d -o vdsm -g kvm -m 0755 {BRICK}/{VOLUME}')
    bricks = [f'{PREFIX}{number}:{BRICK}/{VOLUME}' for number in DOMAIN]
    fixture(first, f'gluster volume create {VOLUME} replica 3 arbiter 1 transport tcp ' + ' '.join(bricks))
    fixture(first, f'gluster volume set {VOLUME} group virt')
    fixture(first, f'gluster volume set {VOLUME} storage.owner-uid 36')
    fixture(first, f'gluster volume set {VOLUME} storage.owner-gid 36')
    fixture(first, f'gluster volume start {VOLUME}')
    info = ET.fromstring(fixture(first, f'gluster --xml volume info {VOLUME}'))
    volume = info.find('./volInfo/volumes/volume')
    inventory = [brick.findtext('name') for brick in volume.findall('./bricks/brick')]
    if (inventory != bricks or volume.findtext('status') != '1'
            or volume.findtext('arbiterCount') != '1'):
        raise RuntimeError('Old HA volume did not match the isolated arbiter layout')
    return {'status': 'PASS', 'volume': VOLUME, 'bricks': inventory, 'state': 'started'}


def offline_repos(number):
    script = f'''set -euo pipefail
test "$(hostname -f)" = {DOMAIN[number]}.rehearsal.test
test "$(cat /sys/class/net/eth0/address)" = 52:54:00:ec:83:{number}
test -z "$(ip -4 route show default)"
test -z "$(ip -6 route show default)"
cd /var/lib/northrack-legacy-probe
/usr/libexec/platform-python - <<'PYTHON'
from pathlib import Path
import install_legacy_packages as retained
retained.ROOT = Path('/var/lib/northrack-legacy-host-packages')
retained.MANIFEST = '{LEGACY_MANIFEST}'
assert retained.verify() == retained.MANIFEST
PYTHON
source=/var/lib/northrack-legacy-host-packages/local-repo/accepted.repo
test ! -e /root/nr-fullha-repos-original
grep -Fx 'baseurl=file:///var/lib/northrack-legacy-host-packages/rpms' "$source"
grep -Fx 'gpgcheck=1' "$source"
mv /etc/yum.repos.d /root/nr-fullha-repos-original
install -d -m 0755 /etc/yum.repos.d
install -m 0644 "$source" /etc/yum.repos.d/nr-retained.repo
restorecon -RF /etc/yum.repos.d
dnf -q --disablerepo='*' --enablerepo=nr-retained makecache
systemctl unmask vdsmd supervdsmd ovirt-ha-agent ovirt-ha-broker
'''
    fixture(number, 'bash -c ' + shlex.quote(script), 240)
    print(f'{DOMAIN[number]} pinned to its verified local RPM set', flush=True)


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the north32 rehearsal hypervisor')
    os.umask(0o077)
    isolation()
    CASE.mkdir(mode=0o700, exist_ok=False)
    for number in DOMAIN:
        create(number)
    for number in DOMAIN:
        prepare(number)
        offline_repos(number)
    result = storage()
    (CASE / 'old-storage.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
