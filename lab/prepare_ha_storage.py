#!/usr/bin/env python3
"""Grow the three disposable HDD images and create the rehearsal HA volume."""
import json
import os
import socket
import xml.etree.ElementTree as ET

from compatibility_host import ssh
from engine_restore_vm import validate_network
from engine_upgrade_lab import IMAGES, STATE, run


NODES = {'el9a': 21, 'el9b': 22, 'el9c': 23}
CAPACITY = 128 * 1024**3
MINIMUM_FREE = 110 * 1024**3
VOLUME = 'nr-compat-ha'
BRICK = '/storage/hdd1/brick/' + VOLUME
BRICKS = {f'172.31.242.{number}:{BRICK}' for number in NODES.values()}


def fixture(name, command):
    return run(*ssh(f'172.31.241.{NODES[name]}', 'sudo -n ' + command), timeout=120).stdout


def inventory():
    reply = ET.fromstring(fixture('el9a', 'gluster --xml volume info'))
    if reply.findtext('opRet') != '0':
        raise RuntimeError('Gluster volume inventory failed')
    return {volume.findtext('name'): volume for volume in reply.findall('./volInfo/volumes/volume')}


def check_bricks(volume):
    actual = {brick.findtext('name') for brick in volume.findall('./bricks/brick')}
    if actual != BRICKS or volume.findtext('replicaCount') != '3':
        raise RuntimeError('Existing HA volume differs from the three expected lab bricks')


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 lab')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    validate_network(run('virsh', 'net-dumpxml', 'nr-engine-quarantine').stdout)
    storage = ET.fromstring(run('virsh', 'net-dumpxml', 'nr-compat-storage').stdout)
    if storage.find('forward') is not None or storage.find('ip') is not None:
        raise RuntimeError('Storage network must be isolated')
    receipt = STATE / 'ha-20261205' / 'ha-storage.json'
    if receipt.exists():
        raise SystemExit('Storage receipt exists. Inspect it before any new action.')

    volumes = inventory()
    if set(volumes) - {'nr-compat-vm', VOLUME} or 'nr-compat-vm' not in volumes:
        raise RuntimeError('Unexpected volume inventory in the disposable pool')
    if VOLUME in volumes:
        check_bricks(volumes[VOLUME])

    mounts = {}
    for name in NODES:
        domain = 'nr-compat-' + name
        xml = ET.fromstring(run('virsh', 'dumpxml', domain).stdout)
        interfaces = {node.find('source').get('network') for node in xml.findall('./devices/interface')}
        if interfaces != {'nr-engine-quarantine', 'nr-compat-storage'}:
            raise RuntimeError(f'Unexpected interfaces on {domain}')
        serial = 'nrcompat-' + name + '-hdd'
        disks = [disk for disk in xml.findall('./devices/disk') if disk.findtext('serial') == serial]
        if len(disks) != 1 or disks[0].find('source').get('file') != str(IMAGES / domain / 'hdd.qcow2'):
            raise RuntimeError(f'Unexpected disposable HDD location on {domain}')
        device = fixture(name, 'readlink -e /dev/disk/by-id/virtio-' + serial).strip()
        source, filesystem, uuid = fixture(name, 'findmnt -n -o SOURCE,FSTYPE,UUID --mountpoint /storage/hdd1').split()
        if not device.startswith('/dev/vd') or source != device + '1' or filesystem != 'xfs':
            raise RuntimeError(f'Unexpected mounted HDD filesystem on {domain}')
        for mount in ('/', '/storage/ssd1'):
            if fixture(name, 'findmnt -n -o UUID --mountpoint ' + mount).strip() == uuid:
                raise RuntimeError(f'HDD UUID overlaps {mount} on {domain}')
        peers = ET.fromstring(fixture(name, 'gluster --xml peer status')).findall('./peerStatus/peer')
        if len(peers) != 2 or any(peer.findtext('connected') != '1' or peer.findtext('state') != '3' for peer in peers):
            raise RuntimeError(f'Gluster peers are not all connected on {domain}')
        mounts[name] = (domain, disks[0].find('target').get('dev'), device, uuid)

    for name, (domain, target, device, uuid) in mounts.items():
        size = int(fixture(name, 'blockdev --getsize64 ' + device))
        if size > CAPACITY:
            raise RuntimeError(f'Refusing to shrink {domain}')
        if size < CAPACITY:
            run('virsh', 'blockresize', domain, target, '128G')
        if int(fixture(name, 'blockdev --getsize64 ' + device)) != CAPACITY:
            raise RuntimeError(f'Guest did not detect the grown size on {domain}')
        if int(fixture(name, 'blockdev --getsize64 ' + device + '1')) < MINIMUM_FREE:
            fixture(name, 'growpart ' + device + ' 1')
        fixture(name, 'xfs_growfs /storage/hdd1')
        available = int(fixture(name, 'df -B1 --output=avail /storage/hdd1').splitlines()[-1])
        if available < MINIMUM_FREE or fixture(name, 'findmnt -n -o UUID --mountpoint /storage/hdd1').strip() != uuid:
            raise RuntimeError(f'HA filesystem capacity or identity failed on {domain}')

    if VOLUME not in volumes:
        for name in NODES:
            fixture(name, 'test ! -e ' + BRICK)
        for name in NODES:
            fixture(name, 'install -d -o vdsm -g kvm -m 0755 ' + BRICK)
            fixture(name, 'restorecon -RF ' + BRICK)
        fixture('el9a', 'gluster volume create ' + VOLUME + ' replica 3 transport tcp ' + ' '.join(sorted(BRICKS)))
    check_bricks(inventory()[VOLUME])
    fixture('el9a', 'gluster volume set ' + VOLUME + ' group virt')
    for key, value in [('cluster.quorum-type', 'auto'), ('storage.owner-uid', '36'), ('storage.owner-gid', '36')]:
        fixture('el9a', f'gluster volume set {VOLUME} {key} {value}')
    if inventory()[VOLUME].findtext('status') != '1':
        fixture('el9a', 'gluster volume start ' + VOLUME)
    if inventory()[VOLUME].findtext('status') != '1':
        raise RuntimeError('HA volume failed to start')
    result = {'status': 'PASS', 'volume': VOLUME, 'bricks': sorted(BRICKS), 'hdd_size_bytes': CAPACITY,
              'filesystem_uuids_preserved': True, 'formatting_performed': False}
    receipt.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
