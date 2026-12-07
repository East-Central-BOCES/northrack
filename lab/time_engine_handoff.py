#!/usr/bin/env python3
"""Time a prepared 4.4 recovery VM and the native 4.5.6 HA Engine in quarantine."""
import json
import os
import shlex
import socket
import subprocess
import time
import xml.etree.ElementTree as ET

from cold_engine_recovery import witness
from compatibility_host import ssh
from engine_restore_vm import validate_network
from engine_upgrade_lab import STATE, run


OLD = 'nr-engine-rollback44'
STANDALONE = 'nr-engine-restore'
OLD_NETWORK = 'nr-engine-rollback44'
NEW_NETWORK = 'nr-engine-quarantine'
STORAGE_NETWORK = 'nr-compat-storage'
PEERS = {'el9b': '172.31.241.22', 'el9d': '172.31.241.24'}
URI = 'qemu:///system?authfile=/etc/ovirt-hosted-engine/virsh_auth.conf'
CASE = STATE / 'handoff-20261206'


def virsh(*args):
    return run('virsh', '-c', 'qemu:///system', *args, timeout=30).stdout.strip()


def fixture(host, command, timeout=45):
    return run(*ssh(PEERS[host], 'sudo -n ' + command), timeout=timeout).stdout.strip()


def old_api():
    guard = ('cd /root/northrack-rollback44 && /usr/libexec/platform-python -c '
             + "'import json; from rollback44_restore import verify_api; print(json.dumps(verify_api()))'")
    output = run('ssh', '-n', '-T', '-i', str(STATE / 'operator'), '-o', 'BatchMode=yes',
                 '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=yes',
                 '-o', 'GlobalKnownHostsFile=/dev/null',
                 '-o', 'UserKnownHostsFile=' + str(STATE / 'rollback-44' / 'guest-known-hosts'),
                 'labadmin@172.31.243.10', 'sudo -n /bin/bash -c ' + shlex.quote(guard),
                 timeout=30).stdout
    record = json.loads(output)
    if (record.get('status') != 'PASS' or record.get('version') != '4.4.8.6-1.el8'
            or not record.get('identity_sets_match')):
        raise RuntimeError('Recovery Engine did not authenticate with the expected inventory')
    return record


def agents():
    status = json.loads(fixture('el9b', 'hosted-engine --vm-status --json'))
    entries = {item['hostname'].split('.')[0]: item for item in status.values()
               if isinstance(item, dict) and 'engine-status' in item}
    if set(entries) != set(PEERS) or not all(e.get('live-data') for e in entries.values()):
        raise RuntimeError('Expected exactly two live hosted-Engine agents')
    return status['global_maintenance'], entries


def live_candidate():
    return [host for host in PEERS if 'HostedEngine' in fixture(
        host, f"virsh -c '{URI}' list --name").splitlines()]


def candidate_down():
    if not agents()[0] or live_candidate():
        return False
    return True


def candidate_api():
    maintenance, entries = agents()
    active = live_candidate()
    if maintenance or len(active) != 1:
        return False
    engine = entries[active[0]]['engine-status']
    if engine.get('vm') != 'up' or engine.get('health') != 'good':
        return False
    if any(not agent.get('conf_on_shared_storage') or agent['score'] <= 0 for agent in entries.values()):
        return False
    status = json.loads(fixture('el9d',
        'python3 /root/northrack-native-ha/native_ha_acceptance.py status'))
    if (status['hosted_engine']['status'] != 'up' or status['workload']['status'] != 'up'
            or status['ha_storage']['status'] != 'active'
            or not all(host['status'] == 'up' for host in status['hosts'].values())):
        return False
    return {'active_host': active[0], 'api': status}


def wait_for(description, check, limit):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass
        time.sleep(4)
    raise RuntimeError(description + ' did not pass before the deadline')


def old_off():
    return virsh('domstate', OLD) == 'shut off'


def stop_old():
    if not old_off():
        virsh('shutdown', OLD, '--mode', 'acpi')
        wait_for('Recovery VM shutdown', old_off, 150)


def start_old():
    if not old_off() or not candidate_down():
        raise RuntimeError('Recovery VM requires a fully quiesced HA candidate')
    virsh('start', OLD)
    return wait_for('Recovery VM authenticated API', old_api, 320)


def stop_candidate():
    active = live_candidate()
    if len(active) != 1 or not old_off():
        raise RuntimeError('Invalid hosted-Engine state before shutdown')
    fixture(active[0], 'hosted-engine --set-maintenance --mode=global')
    wait_for('Global maintenance', lambda: agents()[0], 90)
    fixture(active[0], 'hosted-engine --vm-shutdown')
    wait_for('Candidate shut down on both HA hosts', candidate_down, 180)


def start_candidate():
    if not old_off() or virsh('domstate', STANDALONE) != 'shut off':
        raise RuntimeError('Another Engine is still running')
    if agents()[0]:
        fixture('el9b', 'hosted-engine --set-maintenance --mode=none')
    return wait_for('Candidate authenticated API and HA', candidate_api, 480)


def isolation():
    validate_network(virsh('net-dumpxml', NEW_NETWORK))
    old = ET.fromstring(virsh('net-dumpxml', OLD_NETWORK))
    if (old.find('forward') is not None or old.find('bridge').get('name') != 'nrrollback0'
            or old.find('dns').get('enable') != 'no' or old.find('ip/dhcp') is not None
            or old.find('ip').get('address') != '172.31.243.1'):
        raise RuntimeError('Unexpected recovery network')
    for table, directions in (
            ('nr_engine_rehearsal', ('iifname "nrequar0" oifname != "nrequar0"',
                                      'oifname "nrequar0" iifname != "nrequar0"')),
            ('nr_engine_rollback44', ('iifname "nrrollback0" counter', 'oifname "nrrollback0" counter'))):
        rules = run('nft', 'list', 'table', 'inet', table).stdout.splitlines()
        if not all(any(rule in line and line.rstrip().endswith('drop') for line in rules) for rule in directions):
            raise RuntimeError('Quarantine forwarding guards are missing')
    expected = {OLD: {OLD_NETWORK}, **{'nr-compat-' + host: {NEW_NETWORK, STORAGE_NETWORK} for host in PEERS}}
    for vm, networks in expected.items():
        nics = ET.fromstring(virsh('dumpxml', vm)).findall('./devices/interface')
        if len(nics) != len(networks) or {nic.find('source').get('network') for nic in nics} != networks:
            raise RuntimeError('Unexpected NICs on ' + vm)


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 rehearsal hypervisor')
    os.umask(0o077)
    isolation()
    CASE.mkdir(mode=0o700, exist_ok=False)
    if not old_off() or virsh('domstate', STANDALONE) != 'shut off' or not candidate_api():
        raise RuntimeError('Expected the normal candidate-only baseline')
    samples = {}
    timings = {}

    def mark(name):
        print(name, flush=True)
        samples[name] = witness()

    mark('candidate-baseline')
    try:
        stop_candidate()
        original = start_old()
        mark('4.4-ready-before-handoff')
        started = time.monotonic()
        stop_old()
        timings['handoff_old_off_seconds'] = round(time.monotonic() - started, 1)
        mark('both-engines-down-before-handoff')
        forward = start_candidate()
        mark('4.5-ready-after-handoff')
        timings['handoff_seconds'] = round(time.monotonic() - started, 1)
        started = time.monotonic()
        if not old_off():
            raise RuntimeError('Recovery guest must remain off during handoff')
        stop_candidate()
        timings['rollback_candidate_off_seconds'] = round(time.monotonic() - started, 1)
        mark('both-engines-down-before-rollback')
        returned = start_old()
        if original['boot_id'] == returned['boot_id'] or not candidate_down():
            raise RuntimeError('Expected a new 4.4 boot and the candidate still quiesced')
        mark('4.4-ready-after-rollback')
        timings['rollback_seconds'] = round(time.monotonic() - started, 1)
    finally:
        print('Restoring the lab baseline', flush=True)
        stop_old()
        final = start_candidate()
        mark('candidate-baseline-restored')
    result = {'status': 'PASS', 'scope': 'prepared-image-switch-and-return',
              'timings': timings, 'candidate': forward, 'rollback': returned,
              'final_candidate': final, 'witness': samples, 'old_hosted_ha_exercised': False,
              'backup_or_deploy_included_in_timing': False}
    receipt = CASE / 'handoff.json'
    receipt.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(timings), flush=True)


if __name__ == '__main__':
    main()
