#!/usr/bin/env python3
"""Stage the validated custom appliance and start the isolated bootstrap."""
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import xml.etree.ElementTree as ET

from compatibility_host import ssh
from engine_restore_vm import validate_network
from engine_upgrade_lab import IMAGES, STATE, run


ENGINE = '172.31.241.10'
TARGET = '172.31.241.24'
PRIVATE = '/root/northrack-native-ha'
CASE = STATE / 'ha-20261205'
IMAGE_NAME = 'ha-appliance-456.qcow2'
HELPER = Path(__file__).with_name('start_native_ha_rehearsal.py')


def send_file(path, filename):
    with path.open('rb') as data:
        subprocess.run(ssh(TARGET, f'sudo -n install -m 0600 /dev/stdin {PRIVATE}/{filename}'),
                       stdin=data, check=True, timeout=60)


def pipe(source, destination, timeout):
    with subprocess.Popen(source, stdout=subprocess.PIPE) as producer:
        try:
            subprocess.run(destination, stdin=producer.stdout, check=True, timeout=timeout)
        finally:
            producer.stdout.close()
        if producer.wait(timeout=30):
            raise RuntimeError('Staging source failed')


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 hypervisor')
    os.umask(0o077)
    os.environ['LIBVIRT_DEFAULT_URI'] = 'qemu:///system'
    validate_network(run('virsh', 'net-dumpxml', 'nr-engine-quarantine').stdout)
    storage = ET.fromstring(run('virsh', 'net-dumpxml', 'nr-compat-storage').stdout)
    if storage.find('forward') is not None or storage.find('ip') is not None:
        raise RuntimeError('Storage network must remain isolated')
    firewall = run('nft', 'list', 'table', 'inet', 'nr_engine_rehearsal').stdout
    for rule in ('iifname "nrequar0" oifname != "nrequar0"', 'oifname "nrequar0" iifname != "nrequar0"',
                 'iifname "nrcompstore"', 'oifname "nrcompstore"'):
        if not any(rule in line and line.rstrip().endswith('drop') for line in firewall.splitlines()):
            raise RuntimeError('Required isolation rule is missing: ' + rule)
    if json.loads((CASE / 'ha-storage.json').read_text()).get('status') != 'PASS':
        raise RuntimeError('Disposable HA storage is not ready')
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        ready = subprocess.run(ssh(TARGET, 'sudo -n test -s /var/lib/northrack/compatibility-ready.json'),
                               timeout=12, capture_output=True).returncode == 0
        if ready and (CASE / 'ha-appliance-456.sha256').is_file():
            break
        time.sleep(10)
    else:
        raise RuntimeError('Fixture or appliance preparation did not finish')
    xml = ET.fromstring(run('virsh', 'dumpxml', 'nr-compat-el9d').stdout)
    networks = {nic.find('source').get('network') for nic in xml.findall('./devices/interface')}
    if networks != {'nr-engine-quarantine', 'nr-compat-storage'}:
        raise RuntimeError('Unexpected deployment fixture networks')

    run(*ssh(TARGET, f'sudo -n mkdir -m 0700 {PRIVATE}'))
    run(*ssh(TARGET, f'sudo -n install -m 0600 /dev/stdin {PRIVATE}/appliance.sha256'),
        input=(CASE / 'ha-appliance-456.sha256').read_text().split()[0] + '\n')
    send_file(HELPER, HELPER.name)
    send_file(STATE / 'operator.pub', 'operator.pub')
    # Only the clone's generated rehearsal password is transferred here.
    # Hold the Engine backup off the fixture until the native role pauses.
    pipe(ssh(ENGINE, 'sudo -n cat /root/northrack-engine-rehearsal/clone-admin-password'),
         ssh(TARGET, f'sudo -n install -m 0600 /dev/stdin {PRIVATE}/engine-admin'), 60)
    pipe(['tar', '-S', '-C', str(IMAGES), '-cf', '-', IMAGE_NAME],
         ssh(TARGET, f'sudo -n tar -xf - -C {PRIVATE} --no-same-owner --no-same-permissions'), 1200)
    unit = 'nr-native-ha-bootstrap'
    # Match the fixture's authorized interactive sudo context for the native
    # installer while retaining a bounded unit and SELinux enforcement.
    context = run(*ssh(TARGET, 'sudo -n id -Z')).stdout.strip()
    if context != 'unconfined_u:unconfined_r:unconfined_t:s0-s0:c0.c1023':
        raise RuntimeError('Unexpected native operator SELinux context on the lab fixture')
    result = run(*ssh(TARGET, f'sudo -n systemd-run --unit={unit} --property=RuntimeMaxSec=5500 '
                    f'--property=SELinuxContext={context} /usr/bin/python3 {PRIVATE}/{HELPER.name}'))
    print(result.stdout.strip(), flush=True)


if __name__ == '__main__':
    main()
