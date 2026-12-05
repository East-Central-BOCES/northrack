#!/usr/bin/env python3
"""Repackage only quarantined Engine PKCS#12 copies, preserving identity."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from restore_engine_backup import PRIVATE, isolation


def command(arguments, environment, data=None, pass_fds=()):
    result = subprocess.run(arguments, input=data, capture_output=True, env=environment, pass_fds=pass_fds)
    if result.returncode:
        (PRIVATE / 'p12-conversion-error.log').write_bytes(result.stderr)
        raise RuntimeError('Certificate conversion command failed: ' + arguments[1])
    return result.stdout


def identity(pem):
    key = serialization.load_pem_private_key(pem, password=None)
    public = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    certs = [x509.load_pem_x509_certificate(p).public_bytes(serialization.Encoding.DER)
             for p in re.findall(rb'-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----', pem, re.S)]
    aliases = []
    for bag in pem.split(b'Bag Attributes'):
        if b'-----BEGIN PRIVATE KEY-----' in bag or b'-----BEGIN RSA PRIVATE KEY-----' in bag:
            aliases = re.findall(rb'friendlyName:\s*([^\r\n]+)', bag)
    if not certs or len(aliases) > 1:
        raise ValueError('Unexpected certificate or key alias structure')
    return hashlib.sha256(public).hexdigest(), sorted(hashlib.sha256(c).hexdigest() for c in certs), aliases[0].strip().decode() if aliases else None


def main():
    if os.geteuid():
        raise SystemExit('Run as root inside the isolated rehearsal guest')
    os.umask(0o077)
    isolation()
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'ovirt-engine']).returncode == 0:
        raise SystemExit('Engine must be stopped for copied bundle conversion')
    original = PRIVATE / 'original-p12'
    if original.exists():
        raise SystemExit('Original bundle archive already exists; inspect before retrying')
    sys.path.insert(0, '/usr/share/ovirt-engine/setup')
    from ovirt_engine_setup.engine import constants
    passwords = {getattr(value, 'PKI_PASSWORD') for value in vars(constants).values()
                 if isinstance(value, type) and hasattr(value, 'PKI_PASSWORD')}
    if len(passwords) != 1:
        raise SystemExit('Could not identify the package-defined PKCS#12 password')
    environment = {**os.environ, 'NR_P12_PASSWORD': passwords.pop()}
    files = sorted({p.resolve() for p in Path('/etc/pki/ovirt-engine/keys').glob('*.p12')})
    if not files or any(p.parent != Path('/etc/pki/ovirt-engine/keys') for p in files):
        raise SystemExit('Unexpected PKCS#12 file location')
    candidates = []
    for path in files:
        pem = command(['openssl', 'pkcs12', '-legacy', '-nodes', '-in', str(path),
                       '-passin', 'env:NR_P12_PASSWORD'], environment)
        before = identity(pem)
        target = path.with_suffix('.p12.modern')
        if target.exists():
            raise SystemExit('Unreviewed conversion candidate exists')
        descriptor = os.memfd_create('northrack-p12-conversion', os.MFD_CLOEXEC)
        os.fchmod(descriptor, 0o600)
        args = ['openssl', 'pkcs12', '-export', '-in', f'/proc/self/fd/{descriptor}', '-out', str(target),
                '-passout', 'env:NR_P12_PASSWORD', '-keypbe', 'AES-256-CBC',
                '-certpbe', 'AES-256-CBC', '-macalg', 'SHA256']
        if before[2] is not None:
            args += ['-name', before[2]]
        try:
            os.write(descriptor, pem)
            os.lseek(descriptor, 0, os.SEEK_SET)
            command(args, environment, pass_fds=(descriptor,))
        finally:
            os.close(descriptor)
        after = command(['openssl', 'pkcs12', '-nodes', '-in', str(target),
                         '-passin', 'env:NR_P12_PASSWORD'], environment)
        if identity(after) != before:
            raise SystemExit('Identity mismatch in converted bundle: ' + path.name)
        candidates.append((path, target, path.stat()))
    original.mkdir(mode=0o700)
    for path, target, metadata in candidates:
        shutil.copy2(path, original / path.name)
        os.chmod(original / path.name, 0o600)
        os.chown(target, metadata.st_uid, metadata.st_gid)
        os.chmod(target, stat.S_IMODE(metadata.st_mode))
        target.replace(path)
        subprocess.run(['restorecon', str(path)], check=True)
    report = {'status': 'PASS', 'converted_bundles': len(candidates),
              'encryption': 'AES-256-CBC', 'mac': 'SHA256',
              'certificate_key_chain_and_key_alias_verified': True,
              'originals_private': str(original)}
    (PRIVATE / 'p12-conversion.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
