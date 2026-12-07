#!/usr/bin/env python3
"""Create a fresh replacement HA volume on the quarantined EL9 Gluster pool."""
import json
import grp
import os
import shlex
import socket
import xml.etree.ElementTree as ET

from engine_upgrade_lab import IMAGES, run
from engine_restore_vm import validate_network
from prepare_ha_storage import NODES, fixture, inventory
from stage_old_hosted_engine_hosts import CASE, isolation, virt


VOLUME = 'nr-fullha-new'
MOUNT = '/storage/fullha-new'
BRICK = MOUNT + '/brick/' + VOLUME


def add_disk(name):
    domain = 'nr-compat-' + name
    path = IMAGES / domain / 'fullha-new.qcow2'
    serial = 'nrfullha-' + name + '-new'
    disks = ET.fromstring(virt('dumpxml', domain)).findall('./devices/disk')
    for disk in disks:
        if disk.find('target').get('dev') == 'vdd' or disk.findtext('serial') == serial:
            raise RuntimeError('Replacement disk target already occupied on ' + domain)
    if path.exists():
        raise RuntimeError('Replacement disk image already exists on ' + domain)
    run('qemu-img', 'create', '-f', 'qcow2', str(path), '128G')
    os.chown(path, 0, grp.getgrnam('qemu').gr_gid)
    os.chmod(path, 0o660)
    run('restorecon', str(path))
    virt('attach-disk', domain, str(path), 'vdd', '--driver', 'qemu', '--subdriver', 'qcow2',
         '--targetbus', 'virtio', '--serial', serial, '--live', '--config')
    script = f'''set -euo pipefail
udevadm settle
dev=$(readlink -e /dev/disk/by-id/virtio-{serial})
test "$dev" = /dev/vdd
test "$(blockdev --getsize64 "$dev")" = 137438953472
test "$(lsblk -nro MOUNTPOINTS "$dev" | tr -d '[:space:]')" = ''
test -z "$(wipefs -n --noheadings "$dev")"
test ! -e {MOUNT}
mkfs.xfs -q "$dev"
uuid=$(blkid -s UUID -o value "$dev")
test -n "$uuid"
install -d -m 0755 {MOUNT}
printf 'UUID=%s {MOUNT} xfs defaults 0 0\\n' "$uuid" >> /etc/fstab
mount {MOUNT}
test "$(findmnt -n -o UUID --mountpoint {MOUNT})" = "$uuid"
'''
    fixture(name, 'bash -c ' + shlex.quote(script))


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the isolated north32 lab')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    isolation()
    validate_network(virt('net-dumpxml', 'nr-engine-quarantine'))
    if not CASE.is_dir():
        raise RuntimeError('Expected the full handoff rehearsal')
    if VOLUME in inventory():
        raise RuntimeError('Replacement volume exists. Inspect before retry.')
    aliases = {f'172.31.242.{number}': name for name, number in NODES.items()}
    aliases.update({name + '.rehearsal.test': name for name in (*NODES, 'el9d')})
    for name in NODES:
        outer = ET.fromstring(virt('dumpxml', 'nr-compat-' + name))
        nic_sources = {nic.find('source').get('network') for nic in outer.findall('./devices/interface')}
        if nic_sources != {'nr-engine-quarantine', 'nr-compat-storage'}:
            raise RuntimeError('Unexpected Gluster fixture network')
        peers = ET.fromstring(fixture(name, 'gluster --xml peer status')).findall('./peerStatus/peer')
        observed = [aliases.get(peer.findtext('hostname')) for peer in peers]
        expected = {*NODES, 'el9d'} - {name}
        if (len(observed) != len(expected) or set(observed) != expected
                or any(p.findtext('connected') != '1' or p.findtext('state') != '3' for p in peers)):
            raise RuntimeError('Expected a healthy lab Gluster pool')
        fixture(name, 'test ! -e ' + shlex.quote(BRICK))

    for name in NODES:
        add_disk(name)
        fixture(name, 'install -d -o vdsm -g kvm -m 0755 ' + shlex.quote(BRICK))
        fixture(name, 'restorecon -RF ' + shlex.quote(BRICK))
    bricks = [f'172.31.242.{index}:{BRICK}' for index in NODES.values()]
    fixture('el9a', 'gluster volume create ' + VOLUME + ' replica 3 transport tcp ' + ' '.join(bricks))
    fixture('el9a', 'gluster volume set ' + VOLUME + ' group virt')
    fixture('el9a', 'gluster volume set ' + VOLUME + ' storage.owner-uid 36')
    fixture('el9a', 'gluster volume set ' + VOLUME + ' storage.owner-gid 36')
    fixture('el9a', 'gluster volume start ' + VOLUME)
    volume = inventory()[VOLUME]
    actual = [b.findtext('name') for b in volume.findall('./bricks/brick')]
    if actual != bricks or volume.findtext('status') != '1':
        raise RuntimeError('Replacement volume did not start on the expected replicas')
    result = {'status': 'PASS', 'volume': VOLUME, 'bricks': bricks, 'state': 'started'}
    (CASE / 'replacement-storage.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
