#!/usr/bin/env python3
"""Verify sustained lab host readiness and completed EL9 Gluster peering."""
import argparse
import json
import os
import subprocess
import time
import xml.etree.ElementTree as ET

from restore_engine_backup import PRIVATE, isolation

EXPECTED = {'nr-compat-el9a': ('el9a.rehearsal.test', 'vdsm-4.50.6.1-1.el9'),
            'nr-compat-el9b': ('el9b.rehearsal.test', 'vdsm-4.50.6.1-1.el9'),
            'nr-compat-el8a': ('el8a.rehearsal.test', 'vdsm-4.40.80.6-1.el8')}


def memberships_healthy(memberships):
    allowed = {'el9a': {'el9b.rehearsal.test', '172.31.241.22', '172.31.242.22'},
               'el9b': {'el9a.rehearsal.test', '172.31.241.21', '172.31.242.21'}}
    return set(memberships) == set(allowed) and all(
        len(peers) == 1 and peers[0]['connected'] and peers[0]['state_number'] == '3'
        and peers[0]['hostname'] in allowed[name] for name, peers in memberships.items())


def peers(name):
    ssh = ['ssh', '-n', '-i', '/etc/pki/ovirt-engine/keys/engine_id_rsa',
           '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UserKnownHostsFile=' + str(PRIVATE / 'compat-known-hosts'), 'root@' + name]
    xml = ET.fromstring(subprocess.check_output([*ssh, 'gluster --xml peer status'], text=True))
    if xml.findtext('opRet') != '0':
        raise RuntimeError('Gluster peer query failed')
    return [{'hostname': p.findtext('hostname'), 'connected': p.findtext('connected') == '1',
             'state': p.findtext('stateStr'), 'state_number': p.findtext('state')}
            for p in xml.findall('./peerStatus/peer')]


def main():
    import ovirtsdk4
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reactivate-el9b', action='store_true')
    args = parser.parse_args()
    if os.geteuid():
        raise SystemExit('Run as root in the quarantined Engine')
    os.umask(0o077)
    isolation()
    receipt = PRIVATE / 'coexistence-management.json'
    receipt.unlink(missing_ok=True)
    with ovirtsdk4.Connection(url='https://ovirt-mgr.ecboces.org/ovirt-engine/api',
            username='admin@internal', password=(PRIVATE / 'clone-admin-password').read_text().strip(),
            ca_file='/etc/pki/ovirt-engine/ca.pem', timeout=120) as connection:
        hosts = connection.system_service().hosts_service()
        known = {h.name: h for h in hosts.list() if h.name in EXPECTED}
        if set(known) != set(EXPECTED):
            raise SystemExit('Expected exactly the three prepared lab fixtures')
        for name, host in known.items():
            previous = json.loads((PRIVATE / (name.removeprefix('nr-compat-') + '-enrollment.json')).read_text())
            if host.id != previous['host_id'] or host.address != EXPECTED[name][0]:
                raise SystemExit('Fixture identity differs from its enrollment receipt')
        target = known['nr-compat-el9b']
        if args.reactivate_el9b and target.status.value != 'up':
            if target.status.value != 'non_operational' or target.status_detail != 'gluster_command_failed':
                raise SystemExit('Only the diagnosed lab Gluster failure may be reactivated')
            hosts.host_service(target.id).activate()
        started = time.monotonic()
        stable = None
        last = None
        while time.monotonic() - started < 300:
            actual = [hosts.host_service(h.id).get() for h in known.values()]
            status = {h.name: h.status.value for h in actual}
            if status != last:
                print(json.dumps({'hosts': status}), flush=True)
                last = status
            if all(value == 'up' for value in status.values()):
                if stable is None:
                    stable = time.monotonic()
                if time.monotonic() - stable >= 60:
                    memberships = {name: peers(name + '.rehearsal.test') for name in ('el9a', 'el9b')}
                    if memberships_healthy(memberships):
                        for host in actual:
                            if host.version.full_version != EXPECTED[host.name][1]:
                                raise SystemExit('Reported VDSM core version differs from the fixture')
                        result = {'status': 'PASS', 'stage': 'sustained-old-new-management-and-el9-peering',
                                  'stable_seconds': 60,
                                  'hosts': [{'name': h.name, 'status': h.status.value,
                                             'vdsm': h.version.full_version} for h in actual],
                                  'el9_peers': memberships, 'workload_tests_proven': False,
                                  'production_modified': False, 'lab_only_control_exception': True}
                        receipt.write_text(json.dumps(result, indent=2) + '\n')
                        print(json.dumps(result), flush=True)
                        return
            else:
                stable = None
                if time.monotonic() - started > 15 and any(
                        value in ('non_operational', 'install_failed') for value in status.values()):
                    raise SystemExit('A fixture failed sustained readiness; inspect the private Engine log')
            time.sleep(5)
        raise SystemExit('Sustained readiness/peering deadline expired; no success receipt written')


if __name__ == '__main__':
    main()
