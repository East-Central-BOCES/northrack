#!/usr/bin/env python3
"""Discover and validate the storage and VLAN supplied by MAAS."""
import argparse
import json
from pathlib import Path
import subprocess


def run(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def ancestors(device):
    rows = json.loads(run('lsblk', '-s', '-p', '-J', '-o', 'NAME,TYPE', device))['blockdevices']
    pending = list(rows)
    disks = set()
    while pending:
        row = pending.pop()
        if row['type'] == 'disk':
            disks.add(row['name'])
        pending.extend(row.get('children', []))
    return disks


def discover():
    root_source = run('findmnt', '-rn', '--mountpoint', '/', '-o', 'SOURCE')
    root_disks = ancestors(root_source)
    if not root_disks:
        raise ValueError('Cannot identify the root filesystem devices')
    selected = set()
    disks = []
    for mount in ('/storage/hdd1', '/storage/ssd1'):
        if Path(mount).resolve() != Path(mount):
            raise ValueError('Storage mount must not traverse a symlink')
        source, fstype, uuid = run('findmnt', '-rn', '--mountpoint', mount,
                                   '-o', 'SOURCE,FSTYPE,UUID').split()
        parents = ancestors(source)
        if fstype != 'xfs' or not uuid or len(parents) != 1 or parents & (root_disks | selected):
            raise ValueError(f'Expected a distinct XFS data disk at {mount}')
        device = Path(next(iter(parents))).resolve()
        aliases = sorted(p for p in Path('/dev/disk/by-id').iterdir()
                         if '-part' not in p.name and p.resolve() == device)
        if not aliases:
            raise ValueError(f'No stable disk identity for {mount}')
        selected.update(parents)
        disks.append({'by_id': str(aliases[0]), 'mount': mount})

    links = json.loads(run('ip', '-d', '-j', 'link', 'show', 'type', 'vlan'))
    matches = [link for link in links if link.get('linkinfo', {}).get('info_data', {}).get('id') == 106]
    if len(matches) != 1 or not matches[0].get('link'):
        raise ValueError('Expected exactly one MAAS-configured VLAN 106')
    vlan = matches[0]
    parent = json.loads(run('ip', '-d', '-j', 'link', 'show', vlan['link']))[0]
    if vlan['mtu'] != 9000 or parent['mtu'] != 9000:
        raise ValueError('MAAS storage VLAN and parent must use MTU 9000')
    return {'role': 'host', 'managed_by': 'maas', 'allow_format': False,
            'storage_interface': vlan['ifname'], 'storage_parent': vlan['link'], 'disks': disks}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    print(json.dumps(discover(), indent=2))
