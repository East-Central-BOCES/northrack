#!/usr/bin/env python3
"""Install the verified legacy set only in its credential-free EL8 builder."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import re
from verify_legacy_packages import ROOT, digest

MANIFEST = '1db8a69d27c210b2ce817e767ce901f6f3c127629e147804a865723421d1b35e'
EXPECTED = {
    'vdsm': '4.40.80.6-1.el8', 'vdsm-gluster': '4.40.80.6-1.el8',
    'libvirt-daemon': '7.0.0-14.1.el8', 'qemu-kvm': '5.2.0-16.el8',
    'glusterfs-server': '8.6-1.el8', 'python3-libvirt': '7.0.0-1.el8',
    'kernel-core': '4.18.0-305.7.1.el8_4',
}


def verify():
    checksum = (ROOT / 'ACCEPTED').read_text().strip()
    if checksum != MANIFEST or checksum != digest(ROOT / 'manifest.json'):
        raise SystemExit('Accepted manifest changed')
    manifest = json.loads((ROOT / 'manifest.json').read_text())
    if manifest['role'] != 'legacy-host-fixture' or manifest['signature_failures']:
        raise SystemExit('Legacy RPM signatures have not passed')
    for folder, entries in [('rpms', manifest['packages']), ('keys', manifest['keys'])]:
        for entry in entries:
            name = entry['filename']
            if Path(name).name != name or digest(ROOT / folder / name) != entry['sha256']:
                raise SystemExit('Accepted content changed: ' + name)
    return checksum


def main():
    global ROOT, MANIFEST
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full-host', action='store_true')
    parser.add_argument('--manifest', help='Independently reviewed full-host manifest SHA-256')
    args = parser.parse_args()
    if args.full_host:
        if not args.manifest or not re.fullmatch('[0-9a-f]{64}', args.manifest):
            raise SystemExit('Full-host installation requires the reviewed manifest hash')
        ROOT = Path('/var/lib/northrack-legacy-host-packages')
        MANIFEST = args.manifest
        EXPECTED.update({'ovirt-host': '4.4.8-1.el8', 'ovirt-hosted-engine-ha': '2.4.8-1.el8',
                         'ovirt-hosted-engine-setup': '2.5.3-1.el8'})
    elif args.manifest:
        raise SystemExit('--manifest is only used with --full-host')
    if os.geteuid() or socket.gethostname().split('.')[0] != 'el8-builder':
        raise SystemExit('Restricted to root in the disposable legacy builder')
    os.umask(0o077)
    receipt = Path('/var/lib/northrack-legacy-' + ('full-' if args.full_host else '') + 'builder-installed.json')
    if receipt.exists() or Path('/etc/pki/ovirt-engine/ca.pem').exists():
        raise SystemExit('Builder is not a fresh credential-free installation target')
    checksum = verify()
    # Helper installation uses only signed OS packages, never the live mirrorlists.
    subprocess.run(['dnf', '-y', '--setopt=reposdir=' + str(ROOT / 'repos'),
                    '--setopt=timeout=20', '--setopt=retries=2', '--setopt=gpgcheck=1',
                    '--disablerepo=*', '--enablerepo=nr-base,nr-appstream,nr-powertools',
                    'install', 'createrepo_c'], check=True)
    subprocess.run(['createrepo_c', str(ROOT / 'rpms')], check=True)
    local = ROOT / 'local-repo'
    local.mkdir()
    (local / 'accepted.repo').write_text(
        '[nr-retained]\nname=Verified production-core legacy fixture set\n'
        'baseurl=file://' + str(ROOT / 'rpms') + '\n'
        'enabled=1\ngpgcheck=1\nskip_if_unavailable=0\nmodule_hotfixes=1\n')
    subprocess.run(['systemctl', 'mask', 'vdsmd', 'supervdsmd', 'glusterd',
                    'ovirt-ha-agent', 'ovirt-ha-broker'], check=True)
    requests = (ROOT / 'requested.txt').read_text().splitlines()
    subprocess.run(['dnf', '-y', '--setopt=reposdir=' + str(local), '--disablerepo=*',
                    '--enablerepo=nr-retained', '--setopt=install_weak_deps=False',
                    '--best', 'install'] + requests, check=True)
    installed = {}
    for name, version in EXPECTED.items():
        actual = subprocess.check_output(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}\n', name],
                                         universal_newlines=True).splitlines()
        if version not in actual or (name != 'kernel-core' and actual != [version]):
            raise SystemExit('Installed production-core version differs: ' + name)
        installed[name] = version
    if verify() != checksum:
        raise SystemExit('Accepted set changed during installation')
    result = {'status': 'PASS', 'stage': 'legacy-builder-installed', 'manifest_sha256': checksum,
              'profile': 'full-host' if args.full_host else 'core',
              'installed_core': installed, 'services_masked_until_quarantine': True,
              'exact_running_kernel_verified': False, 'engine_coexistence_proven': False}
    receipt.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
