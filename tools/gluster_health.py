#!/usr/bin/env python3
"""Emit structured Gluster health reports without changing cluster state."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import syslog
import time
import xml.etree.ElementTree as ET


def xml_command(*args):
    result = subprocess.run(['gluster', '--xml', *args], capture_output=True, text=True,
                            check=True, timeout=10)
    root = ET.fromstring(result.stdout)
    if root.findtext('opRet') != '0':
        raise ValueError('Gluster query failed: ' + ' '.join(args))
    return root


def parse_connections(content, volume):
    active = content.split('[oldgraph[0]]', 1)[0]
    pattern = r'\[xlator\.protocol\.client\.(' + re.escape(volume) + r'-client-\d+)\.priv\]\nconnected=([01])'
    return {name: value == '1' for name, value in re.findall(pattern, active)}


def heal_connections(volume, count):
    pid = int((Path('/run/gluster/shd') / volume / (volume + '-shd.pid')).read_text())
    if b'--process-name\x00glustershd\x00' not in Path(f'/proc/{pid}/cmdline').read_bytes():
        raise ValueError('Self-heal PID has an unexpected process identity')
    directory = Path('/run/gluster')
    pattern = f'glusterdump.{pid}.dump.*'
    before = set(directory.glob(pattern))
    os.kill(pid, signal.SIGUSR1)
    created = set()
    try:
        for _ in range(50):
            created.update(set(directory.glob(pattern)) - before)
            if created:
                latest = max(created, key=lambda path: path.stat().st_mtime_ns)
                clients = parse_connections(latest.read_text(), volume)
                if len(clients) == count:
                    return clients
            time.sleep(0.1)
    finally:
        for path in created:
            path.unlink(missing_ok=True)
    raise ValueError('Incomplete self-heal client connection report')


def heal_entries(root, expected):
    bricks = root.findall('.//healInfo/bricks/brick')
    if len(bricks) != expected or any(brick.findtext('status') != 'Connected' for brick in bricks):
        raise ValueError('Not all expected heal bricks are connected')
    counts = [int(brick.findtext('numberOfEntries')) for brick in bricks]
    if any(count < 0 for count in counts):
        raise ValueError('Invalid heal entry count')
    return sum(counts)


def inspect_volume(name):
    info = xml_command('volume', 'info', name)
    volumes = info.findall('.//volumes/volume')
    if len(volumes) != 1 or volumes[0].findtext('name') != name or volumes[0].findtext('status') != '1':
        raise ValueError('Expected volume is not started')
    count = int(volumes[0].findtext('brickCount'))
    if count <= 0:
        raise ValueError('Volume has no bricks')
    pending = heal_entries(xml_command('volume', 'heal', name, 'info'), count)
    split_brain = heal_entries(xml_command('volume', 'heal', name, 'info', 'split-brain'), count)
    clients = heal_connections(name, count)
    return {'pending': pending, 'split_brain': split_brain,
            'heal_clients': clients, 'connected': all(clients.values())}


def report(config, previous, now):
    names = config['volumes']
    if not names or len(names) != len(set(names)) or any(not re.fullmatch(r'[A-Za-z0-9_-]+', n) for n in names):
        raise ValueError('Configure the expected nonempty volume list')
    peers = xml_command('peer', 'status').findall('.//peerStatus/peer')
    connected = all(p.findtext('connected') == '1' and p.findtext('state') == '3' for p in peers)
    if len(peers) != config['expected_peers']:
        raise ValueError('Unexpected peer count')
    states = {}
    critical = not connected
    healing = False
    for name in names:
        item = inspect_volume(name)
        prior = previous.get('volumes', {}).get(name, {})
        progress = item['pending'] < prior.get('pending', item['pending'])
        item['last_progress'] = now if progress or not item['pending'] else prior.get('last_progress', now)
        stalled = item['pending'] > 0 and now - item['last_progress'] >= 900
        critical |= bool(item['split_brain'] or not item['connected'] or stalled)
        healing |= item['pending'] > 0
        item['heal_stalled'] = stalled
        states[name] = item
    status = 'critical' if critical else ('healing' if healing else 'healthy')
    return {'status': status, 'peers_connected': connected, 'volumes': states,
            'recovered': status == 'healthy' and previous.get('status') in ('critical', 'healing', 'unknown')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    state = Path('/var/lib/northrack-monitoring')
    state.mkdir(mode=0o700, exist_ok=True)
    path = state / 'last-report.json'
    try:
        previous = json.loads(path.read_text()) if path.exists() else {}
        current = report(json.loads(args.config.read_text()), previous, time.time())
    except Exception as exc:
        current = {'status': 'unknown', 'recovered': False, 'check_error': str(exc)}
    current.update({'schema': 1, 'host': socket.getfqdn(), 'check': 'gluster',
                    'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()})
    encoded = json.dumps(current, sort_keys=True)
    severity = {'healthy': syslog.LOG_INFO, 'healing': syslog.LOG_NOTICE,
                'critical': syslog.LOG_CRIT, 'unknown': syslog.LOG_ERR}[current['status']]
    syslog.openlog('northrack-health', syslog.LOG_PID, syslog.LOG_DAEMON)
    syslog.syslog(severity, encoded)
    print(encoded, flush=True)
    temporary = state / '.last-report.json'
    temporary.write_text(encoded + '\n')
    os.replace(temporary, path)


if __name__ == '__main__':
    main()
