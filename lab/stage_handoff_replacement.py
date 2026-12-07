#!/usr/bin/env python3
"""Prepare a disposable EL9 deployment host on the shared handoff subnet."""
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

from compatibility_host import MANIFEST, cloud
from engine_upgrade_lab import IMAGES, IMAGE_NAME, IMAGE_SHA, STATE, run, sha256
from stage_old_hosted_engine_hosts import CASE, DOMAIN, ENGINE, NETWORK, PREFIX, isolation, remote, virt


NUMBER = 31
NAME = 'nr-fullha-el9-31'
MAC = '52:54:00:ec:93:31'
STORAGE_MAC = '52:54:00:ec:94:31'
STORAGE = 'nr-compat-storage'
PRIVATE = '/root/nr-fullha-new'
CACHE = 'rpms-' + MANIFEST


def create():
    base = IMAGES / IMAGE_NAME
    if sha256(base) != IMAGE_SHA or NAME in virt('list', '--all', '--name').splitlines():
        raise RuntimeError('Expected the retained EL9 base and a new fixture')
    network = ET.fromstring(virt('net-dumpxml', STORAGE))
    if network.find('forward') is not None or network.find('ip') is not None:
        raise RuntimeError('Replacement storage network must remain unrouted')
    directory = IMAGES / NAME
    directory.mkdir(mode=0o750)
    qemu = grp.getgrnam('qemu').gr_gid
    os.chown(directory, 0, qemu)
    os.chmod(directory, 0o750)
    disk = directory / 'os.qcow2'
    run('qemu-img', 'create', '-f', 'qcow2', '-F', 'qcow2', '-b', str(base), str(disk), '120G')
    user, nic = cloud('el9d', (STATE / 'operator.pub').read_text().strip())
    user.update(hostname=NAME, fqdn=NAME + '.rehearsal.test')
    lookup = f'127.0.0.1 localhost\n::1 localhost\n{ENGINE} ovirt-mgr.ecboces.org ovirt-mgr\n'
    lookup += ''.join(f'{PREFIX}{number} {name}.rehearsal.test {name}\n' for number, name in DOMAIN.items())
    lookup += f'{PREFIX}{NUMBER} {NAME}.rehearsal.test {NAME}\n'
    for item in user['write_files']:
        if item['path'] == '/etc/hosts':
            item['content'] = lookup
        if item['path'] == '/etc/chrony.conf':
            item['content'] = 'local stratum 10\nmakestep 1.0 3\nrtcsync\n'
    nic['ethernets']['eth0']['match']['macaddress'] = MAC
    nic['ethernets']['eth0']['addresses'] = [PREFIX + str(NUMBER) + '/24']
    nic['ethernets']['eth1']['match']['macaddress'] = STORAGE_MAC
    nic['vlans']['storage106']['addresses'] = ['172.31.242.31/24']
    seed = directory / 'seed.iso'
    with tempfile.TemporaryDirectory(dir=CASE) as temp:
        stage = Path(temp)
        (stage / 'user-data').write_text('#cloud-config\n' + yaml.safe_dump(user))
        (stage / 'meta-data').write_text('instance-id: ' + NAME + '\n')
        (stage / 'network-config').write_text(yaml.safe_dump(nic))
        run('xorriso', '-as', 'mkisofs', '-quiet', '-V', 'cidata', '-J', '-r', '-o', str(seed),
            'user-data', 'meta-data', 'network-config', cwd=stage, timeout=60)
    for path, mode in ((disk, 0o660), (seed, 0o440)):
        os.chown(path, 0, qemu)
        os.chmod(path, mode)
    run('restorecon', '-RF', str(directory))
    run('virt-install', '--connect', 'qemu:///system', '--name', NAME, '--memory', '12288',
        '--vcpus', '4', '--cpu', 'host-passthrough', '--import', '--os-variant', 'rocky9',
        '--disk', f'path={disk},format=qcow2,bus=virtio', '--disk', f'path={seed},device=cdrom',
        '--network', f'network={NETWORK},model=virtio,mac={MAC}',
        '--network', f'network={STORAGE},model=virtio,mac={STORAGE_MAC}',
        '--graphics', 'none', '--noautoconsole', timeout=90)


def command(text, timeout=90):
    return run(*remote(NUMBER, text), timeout=timeout).stdout


def send(path, target):
    dest = remote(NUMBER, 'install -m 0600 /dev/stdin ' + shlex.quote(target))
    dest.remove('-n')
    with path.open('rb') as stream:
        subprocess.run(dest, stdin=stream, check=True, timeout=90)


def prepare():
    for _ in range(40):
        if subprocess.run(remote(NUMBER, 'true', accept=True), capture_output=True, timeout=12).returncode == 0:
            break
        time.sleep(4)
    else:
        raise RuntimeError('Replacement fixture did not boot')
    command('timeout 120 cloud-init status --wait', 135)
    command('install -d -m 0700 ' + PRIVATE)
    command('install -d -m 0755 /var/lib/northrack')
    with subprocess.Popen(['tar', '-C', '/var/lib/northrack', '-cf', '-', CACHE], stdout=subprocess.PIPE) as source:
        dest = remote(NUMBER, 'tar -xf - -C /var/lib/northrack')
        dest.remove('-n')
        try:
            subprocess.run(dest, stdin=source.stdout, check=True, timeout=1100)
        finally:
            source.stdout.close()
        if source.wait(timeout=30):
            raise RuntimeError('Package set transfer failed')
    send(Path(__file__).with_name('accepted_set.py'), PRIVATE + '/accepted_set.py')
    script = f'''set -euo pipefail
test "$(hostname -f)" = {NAME}.rehearsal.test
test "$(cat /sys/class/net/eth0/address)" = {MAC}
test "$(cat /sys/class/net/eth1/address)" = {STORAGE_MAC}
test "$(ip -4 -o addr show dev eth0 | awk '{{print $4}}')" = {PREFIX}{NUMBER}/24
test -z "$(ip -4 route show default)"
test -z "$(ip -6 route show default)"
test "$(getenforce)" = Enforcing
test -c /dev/kvm
if ! ip link show storage106 >/dev/null 2>&1; then
 nmcli connection add type vlan con-name storage106 ifname storage106 dev eth1 id 106 \
  ipv4.method manual ipv4.addresses 172.31.242.31/24 ipv4.never-default yes ipv6.method disabled \
  802-3-ethernet.mtu 9000 connection.autoconnect yes
 nmcli connection up storage106
fi
test "$(ip -4 -o addr show dev storage106 | awk '{{print $4}}')" = 172.31.242.31/24
p=/var/lib/northrack/{CACHE}
python3 {PRIVATE}/accepted_set.py "$p" {MANIFEST} host
for key in "$p"/keys/*; do rpmkeys --import "$key"; done
test ! -e /var/lib/northrack/repos-before-handoff
mv /etc/yum.repos.d /var/lib/northrack/repos-before-handoff
mkdir -m 0755 /etc/yum.repos.d
cat > /etc/yum.repos.d/accepted.repo <<REPO
[northrack-accepted]
name=Accepted host RPMs for the isolated handoff
baseurl=file://$p/rpms
enabled=1
gpgcheck=1
skip_if_unavailable=0
REPO
dnf -y --disablerepo='*' --enablerepo=northrack-accepted --setopt=install_weak_deps=0 install \
  firewalld ovirt-host ovirt-hosted-engine-setup vdsm-gluster glusterfs-fuse sanlock
systemctl enable --now firewalld virtqemud.socket virtproxyd.socket virtnetworkd.socket virtstoraged.socket virtlogd.socket
virsh -c qemu:///system list --all
test "$(rpm -q --qf '%{{VERSION}}-%{{RELEASE}}' vdsm)" = 4.50.6.1-1.el9
test "$(rpm -q --qf '%{{VERSION}}-%{{RELEASE}}' ovirt-hosted-engine-setup)" = 2.7.2-1.el9
test ! -e /etc/ovirt-hosted-engine/hosted-engine.conf
'''
    log = CASE / 'replacement-host-install.log'
    with log.open('x') as output:
        subprocess.run(remote(NUMBER, 'bash -c ' + shlex.quote(script)), stdout=output,
                       stderr=subprocess.STDOUT, timeout=1200, check=True)
    result = {'status': 'PASS', 'host': NAME, 'address': PREFIX + str(NUMBER),
              'storage_address': '172.31.242.31', 'vdsm': '4.50.6.1-1.el9',
              'rpm_manifest': MANIFEST}
    (CASE / 'replacement-host.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the isolated north32 lab')
    os.umask(0o077)
    isolation()
    create()
    prepare()
