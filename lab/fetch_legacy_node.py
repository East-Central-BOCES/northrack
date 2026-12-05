#!/usr/bin/env python3
"""Authenticate archived oVirt Node media for a disposable compatibility VM."""
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess

from engine_upgrade_lab import STATE, IMAGES

NAME = 'ovirt-node-ng-installer-4.4.8-2021090310.el8.iso'
URL = 'https://resources.ovirt.org/pub/ovirt-4.4/iso/ovirt-node-ng-installer/4.4.8-2021090310/el8/'
FINGERPRINT = '31A5D7837FAD7CB286CD3469AB8C4F9DFE590CB7'
PUBLISHED_MD5 = 'e75ac6f671c666140a205e6eab3d0c4a'


def fetch(url, path):
    subprocess.run(['curl', '--proto', '=https', '--proto-redir', '=https', '--fail', '--location',
                    '--retry', '2', '--connect-timeout', '15', '--max-time', '1800',
                    '--max-filesize', '3221225472', '--silent', '--show-error', '--output', str(path), url], check=True)


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable rehearsal hypervisor')
    os.umask(0o077)
    root = STATE / 'legacy-media'
    if root.exists() or (IMAGES / NAME).exists():
        raise SystemExit('Legacy media state exists; inspect before retrying')
    root.mkdir(mode=0o700)
    home = root / 'gnupg'
    home.mkdir(mode=0o700)
    key = root / 'RPM-GPG-ovirt-v3'
    fetch('https://resources.ovirt.org/pub/keys/RPM-GPG-ovirt-v3', key)
    gpg = ['gpg', '--homedir', str(home), '--batch']
    subprocess.run([*gpg, '--import', str(key)], check=True, capture_output=True)
    listing = subprocess.check_output([*gpg, '--with-colons', '--fingerprint'], text=True)
    fingerprints = [line.split(':')[9] for line in listing.splitlines() if line.startswith('fpr:')]
    if not fingerprints or fingerprints[0] != FINGERPRINT:
        raise SystemExit('Publisher signing-key fingerprint mismatch')
    checksum = root / (NAME + '.md5sum')
    signature = root / (NAME + '.md5sum.sig')
    fetch(URL + checksum.name, checksum)
    fetch(URL + signature.name, signature)
    result = subprocess.run([*gpg, '--status-fd=1', '--verify', str(signature), str(checksum)], capture_output=True, text=True)
    (root / 'signature-verification.log').write_text(result.stdout + result.stderr)
    if result.returncode or '[GNUPG:] VALIDSIG ' + FINGERPRINT not in result.stdout:
        raise SystemExit('Publisher checksum signature did not validate')
    if checksum.read_text().strip() != PUBLISHED_MD5:
        raise SystemExit('Published checksum differs from the selected release')
    temporary = IMAGES / (NAME + '.partial')
    print('Publisher key and signed checksum verified; downloading archived Node installer.', flush=True)
    fetch(URL + NAME, temporary)
    md5, sha = hashlib.md5(), hashlib.sha256()
    with temporary.open('rb') as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            md5.update(chunk)
            sha.update(chunk)
    if md5.hexdigest() != PUBLISHED_MD5:
        raise SystemExit('Installer does not match the signed publisher checksum')
    temporary.rename(IMAGES / NAME)
    status = {'status': 'PASS', 'stage': 'legacy-media-retained', 'file': str(IMAGES / NAME),
              'publisher_signer': FINGERPRINT, 'publisher_checksum_algorithm': 'MD5',
              'publisher_checksum_signature_verified': True, 'retained_sha256': sha.hexdigest(),
              'bytes': (IMAGES / NAME).stat().st_size,
              'installed_stack_match_pending': True}
    (root / 'status.json').write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status), flush=True)


if __name__ == '__main__':
    main()
