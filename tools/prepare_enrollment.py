#!/usr/bin/env python3
"""Initialize native VDSM/LVM enrollment state on a clean provisioned host."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from discover_host import discover


def metadata_only(device_file, diagnostic):
    entries = [line.strip() for line in device_file.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    changes = [line.strip() for line in diagnostic.splitlines() if line.strip()]
    return not entries and bool(changes) and all(
        re.fullmatch(r'(PRODUCT_UUID|HOSTNAME)=\S+: add', line) for line in changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path)
    args = parser.parse_args()
    if os.geteuid():
        raise SystemExit('Run as root on the clean provisioned host')
    os.umask(0o077)
    receipt = Path('/var/lib/northrack/enrollment-preflight.json')
    receipt.unlink(missing_ok=True)
    config = json.loads(args.config.read_text())
    provisioned = json.loads(Path('/var/lib/northrack/provisioned.json').read_text())
    if provisioned['role'] != 'host' or provisioned['configuration'] != config or config.get('managed_by') != 'maas':
        raise SystemExit('Matching MAAS-managed provisioning receipt required')
    actual = discover()
    if any(config.get(key) != value for key, value in actual.items()):
        raise SystemExit('Mounted storage or network differs from the provisioned configuration')
    from vdsm.common import libvirtconnection
    from vdsm.storage import lvmconf
    if libvirtconnection.get().listAllDomains():
        raise SystemExit('Enrollment preparation requires a host with no defined VMs')
    filename = lvmconf.configured_value('devices', 'devicesfile')
    if not filename or Path(filename).name != filename:
        raise SystemExit('Unexpected LVM devices-file location')
    path = Path('/etc/lvm/devices') / filename
    before = path.read_bytes() if path.exists() else None
    configure = subprocess.run(['vdsm-tool', 'config-lvm-filter', '-y'], capture_output=True, text=True)
    check = subprocess.run(['lvmdevices', '--check'], capture_output=True, text=True)
    repaired = False
    if check.returncode:
        if check.returncode != 5 or not path.is_file() or not metadata_only(path.read_text(), check.stdout):
            raise SystemExit('LVM devices validation requires operator investigation; no automatic repair performed')
        subprocess.run(['lvmdevices', '--update'], check=True, capture_output=True, text=True)
        repaired = True
        configure = subprocess.run(['vdsm-tool', 'config-lvm-filter', '-y'], capture_output=True, text=True)
    if configure.returncode:
        print(configure.stdout + configure.stderr)
        raise SystemExit('Native VDSM LVM configuration did not complete')
    subprocess.run(['lvmdevices', '--check'], check=True, capture_output=True, text=True)
    status = {'status': 'PASS', 'stage': 'enrollment-preflight',
              'changed': before != path.read_bytes(), 'native_identity_metadata_initialized': repaired,
              'devices_file': str(path), 'formatting_performed': False}
    receipt.write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status))


if __name__ == '__main__':
    main()
