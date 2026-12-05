#!/usr/bin/env python3
"""Verify and retain the resolved legacy fixture RPMs without installing them."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess

ROOT = Path('/var/lib/northrack-legacy-packages')
KEYS = {
    'RPM-GPG-ovirt-v3': 'https://resources.ovirt.org/pub/keys/RPM-GPG-ovirt-v3',
    'RPM-GPG-KEY-CentOS-SIG-Virtualization': 'https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Virtualization',
    'RPM-GPG-KEY-CentOS-SIG-Storage': 'https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Storage',
    'RPM-GPG-KEY-CentOS-SIG-NFV': 'https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-NFV',
}
CORE = {'vdsm': 'vdsm-4.40.80.6-1.el8.src.rpm',
        'libvirt': 'libvirt-7.0.0-14.1.el8.src.rpm',
        'qemu-kvm': 'qemu-kvm-5.2.0-16.el8.src.rpm'}


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def main():
    global ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--full-host', action='store_true')
    args = parser.parse_args()
    if args.full_host:
        ROOT = Path('/var/lib/northrack-legacy-host-packages')
        KEYS.update({
            'RPM-GPG-KEY-CentOS-SIG-OpsTools': 'https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-OpsTools',
            'RPM-GPG-KEY-CentOS-SIG-Cloud': 'https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Cloud',
        })
    if os.geteuid() or socket.gethostname().split('.')[0] != 'el8-builder':
        raise SystemExit('Restricted to root in the disposable legacy package builder')
    os.umask(0o077)
    if (ROOT / 'ACCEPTED').exists():
        raise SystemExit('Already accepted; inspect the retained evidence')
    if not (ROOT / 'resolution.log').read_text().rstrip().endswith('Resolution completed. RPM signatures, retained manifest, and installation remain separate gates.'):
        raise SystemExit('Dependency resolution did not complete')
    # Retain files before any later DNF transaction can delete download-only paths.
    for rpm in (ROOT / 'transaction-rpms').glob('*.rpm'):
        target = ROOT / 'rpms' / rpm.name
        if target.exists() and digest(target) != digest(rpm):
            raise SystemExit('Different RPM content under the same filename')
        shutil.copy2(str(rpm), str(target))
    keys = ROOT / 'keys'
    keys.mkdir(exist_ok=True)
    sources = dict(KEYS)
    for name, url in KEYS.items():
        subprocess.run(['curl', '--proto', '=https', '--proto-redir', '=https', '--fail', '--location',
                        '--retry', '2', '--connect-timeout', '15', '--max-time', '60', '--silent', '--show-error',
                        '--output', str(keys / name), url], check=True)
    name = 'RPM-GPG-KEY-rockyofficial'
    shutil.copy2('/etc/pki/rpm-gpg/' + name, str(keys / name))
    sources[name] = 'file:///etc/pki/rpm-gpg/' + name
    for key in keys.iterdir():
        subprocess.run(['rpmkeys', '--import', str(key)], check=True)
    packages, failures = [], []
    files = sorted((ROOT / 'rpms').glob('*.rpm'))
    if not files:
        raise SystemExit('No downloaded RPMs')
    with (ROOT / 'rpm-signatures.txt').open('w') as log:
        for rpm in files:
            result = subprocess.run(['rpmkeys', '--checksig', '--verbose', str(rpm)], stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, universal_newlines=True)
            log.write(result.stdout)
            if result.returncode or not any('Signature' in line and line.rstrip().endswith(': OK')
                                            for line in result.stdout.splitlines()):
                failures.append(rpm.name)
            source = subprocess.check_output(['rpm', '-qp', '--qf', '%{SOURCERPM}', str(rpm)],
                                             universal_newlines=True, stderr=subprocess.DEVNULL)
            for family, exact in CORE.items():
                if (source.startswith(family + '-') and source[len(family) + 1:len(family) + 2].isdigit()
                        and source != exact):
                    raise SystemExit('Rejected mixed core source build: ' + rpm.name)
            metadata = subprocess.check_output(['rpm', '-qp', '--qf', '%{NAME} %{EPOCHNUM}:%{VERSION}-%{RELEASE} %{ARCH}', str(rpm)],
                                               universal_newlines=True, stderr=subprocess.DEVNULL)
            if metadata.split()[-1] not in ('x86_64', 'noarch'):
                raise SystemExit('Rejected unexpected package architecture')
            packages.append({'filename': rpm.name, 'nevra': metadata, 'source_rpm': source, 'sha256': digest(rpm)})
    manifest = {'role': 'legacy-host-fixture', 'packages': packages, 'signature_failures': failures,
                'keys': [{'filename': key.name, 'sha256': digest(key), 'source': sources[key.name]}
                         for key in sorted(keys.iterdir())]}
    (ROOT / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    if failures:
        raise SystemExit('Unverified RPMs: ' + ', '.join(failures))
    checksum = digest(ROOT / 'manifest.json')
    (ROOT / 'ACCEPTED').write_text(checksum + '\n')
    print(json.dumps({'status': 'PASS', 'stage': 'legacy-rpm-signatures-verified',
                      'packages': len(files), 'manifest_sha256': checksum,
                      'installation_performed_by_this_check': False, 'engine_coexistence_proven': False}), flush=True)


if __name__ == '__main__':
    main()
