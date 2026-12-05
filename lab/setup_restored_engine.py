#!/usr/bin/env python3
"""Upgrade only the isolation-verified restored Engine using accepted RPMs."""
import argparse
import http.client
import json
import os
from pathlib import Path
import ssl
import socket
import subprocess
import time
import urllib.error
import urllib.request

from cryptography import x509
from cryptography.hazmat.primitives import serialization

from restore_engine_backup import PRIVATE, isolation


MANIFEST = '48c391a6126c9ac5bd1dd56a6f81759f741d7ee8d3ef8517d323d4acbbd9e893'
CACHE = Path('/var/lib/northrack-engine-rpms-456-complete')


def main(verify_only=False):
    if os.geteuid():
        raise SystemExit('Run as root inside the isolated rehearsal guest')
    os.umask(0o077)
    isolation()
    receipt = json.loads((PRIVATE / 'restore-status.json').read_text())
    if receipt['status'] != 'PASS' or receipt['stage'] != 'backup-restored':
        raise SystemExit('Backup restore has not passed')
    if verify_only:
        if ('Execution of setup completed successfully' not in (PRIVATE / 'setup-output.log').read_text()
                or (PRIVATE / 'repositories-before-setup').exists()):
            raise SystemExit('A completed setup and repository restoration are required')
        verify(time.monotonic(), (PRIVATE / 'ca-before-setup.pem').read_bytes(), 'readiness-only')
        return
    status_file = PRIVATE / 'setup-status.json'
    saved = PRIVATE / 'repositories-before-setup'
    if status_file.exists() or saved.exists():
        raise SystemExit('Previous setup state exists; inspect or roll back before retrying')
    subprocess.run(['python3', '/opt/northrack-rehearsal/tools/accepted_set.py', str(CACHE), MANIFEST, 'engine'], check=True)
    original_ca = Path('/etc/pki/ovirt-engine/ca.pem').read_bytes()
    (PRIVATE / 'ca-before-setup.pem').write_bytes(original_ca)
    answers = PRIVATE / 'setup-answers.conf'
    # Preserve the existing internal authentication rather than introducing
    # Keycloak as part of this migration rehearsal.
    answers.write_text('[environment:default]\nOVESETUP_CONFIG/keycloakEnable=bool:False\nOVESETUP_PKI/renew=bool:True\n')
    repos = Path('/etc/yum.repos.d')
    repos.rename(saved)
    started = time.monotonic()
    try:
        repos.mkdir(mode=0o755)
        (repos / 'rehearsal-accepted.repo').write_text(
            '[northrack-engine-rehearsal]\nname=Accepted Engine rehearsal packages\n'
            f'baseurl=file://{CACHE}/rpms\nenabled=1\ngpgcheck=1\nskip_if_unavailable=0\n')
        subprocess.run(['systemctl', 'unmask', 'ovirt-engine.service'], check=True)
        with (PRIVATE / 'setup-output.log').open('w') as output:
            result = subprocess.run(['engine-setup', '--offline', '--accept-defaults', '--config-append=' + str(answers)],
                                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
    finally:
        if repos.exists():
            repos.rename(PRIVATE / ('repositories-used-' + str(time.time_ns())))
        saved.rename(repos)
    if result.returncode:
        status = {'status': 'FAILED', 'stage': 'engine-setup', 'exit_code': result.returncode,
                  'private_logs': str(PRIVATE), 'elapsed_seconds': round(time.monotonic() - started, 1)}
        status_file.write_text(json.dumps(status, indent=2) + '\n')
        print(json.dumps(status))
        raise SystemExit(result.returncode)
    verify(started, original_ca, 'setup-and-readiness')


def verify(started, original_ca, timing_scope):
    isolation()
    status_file = PRIVATE / 'setup-status.json'
    old_ca = x509.load_pem_x509_certificate(original_ca)
    current_ca = Path('/etc/pki/ovirt-engine/ca.pem').read_bytes()
    new_ca = x509.load_pem_x509_certificate(current_ca)
    public = lambda cert: cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if public(old_ca) != public(new_ca) or old_ca.subject != new_ca.subject:
        raise SystemExit('CA public key or subject changed; host trust has not been preserved')
    context = ssl.create_default_context(cafile='/etc/pki/ovirt-engine/ca.pem')
    deadline = time.monotonic() + 180
    api_status = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen('https://ovirt-mgr.ecboces.org/ovirt-engine/api', context=context, timeout=5) as response:
                api_status = response.status
        except urllib.error.HTTPError as error:
            api_status = error.code
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionResetError, http.client.RemoteDisconnected):
            time.sleep(2)
            continue
        if api_status in (200, 401):
            break
        time.sleep(2)
    else:
        raise SystemExit('Restored Engine API did not become ready; private logs retained')
    subprocess.run(['systemctl', 'is-active', '--quiet', 'ovirt-engine'], check=True)
    subprocess.run(['python3', '/opt/northrack-rehearsal/tools/accepted_set.py', str(CACHE), MANIFEST, 'engine'], check=True)
    version = subprocess.check_output(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine'], text=True)
    if version != '4.5.6-1.el9':
        raise SystemExit('Engine package version changed outside the reviewed release')
    status = {'status': 'PASS', 'stage': 'engine-setup-and-local-api', 'engine': version,
              'api_http_status': api_status, 'tls_verified': True, 'isolation_verified': True,
              'ca_public_key_and_subject_unchanged': True, 'ca_certificate_changed': original_ca != current_ca,
              'authenticated_api_pending': True, 'host_coexistence_pending': True,
              'timing_scope': timing_scope,
              'elapsed_seconds': round(time.monotonic() - started, 1)}
    status_file.write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-only', action='store_true', help='Resume readiness checks after successful setup')
    main(parser.parse_args().verify_only)
