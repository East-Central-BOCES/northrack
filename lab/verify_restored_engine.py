#!/usr/bin/env python3
"""Authenticate only to the isolated clone using a private clone-only password."""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import ssl
import subprocess
import urllib.request
import xml.etree.ElementTree as ET

from restore_engine_backup import PRIVATE, isolation


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        return None


def main():
    if os.geteuid():
        raise SystemExit('Run as root inside the isolated rehearsal guest')
    os.umask(0o077)
    isolation()
    setup = json.loads((PRIVATE / 'setup-status.json').read_text())
    if setup['status'] != 'PASS' or not setup['ca_public_key_and_subject_unchanged']:
        raise SystemExit('Setup and CA identity verification must pass first')
    password_file = PRIVATE / 'clone-admin-password'
    complete = PRIVATE / 'clone-admin-reset.complete'
    if not complete.exists():
        if password_file.exists():
            raise SystemExit('Interrupted clone password reset; inspect before retrying')
        password_file.write_text('Nr9!' + secrets.token_urlsafe(32) + '\n')
        expires = (datetime.now(timezone.utc) + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%SZ')
        with (PRIVATE / 'clone-admin-reset.log').open('w') as output:
            result = subprocess.run(['ovirt-aaa-jdbc-tool', 'user', 'password-reset', 'admin',
                                     '--password=file:' + str(password_file), '--password-valid-to=' + expires],
                                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        if result.returncode:
            raise SystemExit('Clone-only password reset failed; private logs retained')
        complete.write_text('Clone-only admin password reset completed\n')
    password = password_file.read_text().strip()
    credentials = base64.b64encode(('admin@internal:' + password).encode()).decode()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile='/etc/pki/ovirt-engine/ca.pem')), NoRedirect())

    def request(path):
        isolation()
        req = urllib.request.Request('https://ovirt-mgr.ecboces.org/ovirt-engine/api' + path,
                                     headers={'Authorization': 'Basic ' + credentials, 'Accept': 'application/xml'})
        with opener.open(req, timeout=20) as response:
            if response.status != 200:
                raise ValueError('Authenticated API returned an unexpected status')
            return ET.fromstring(response.read())

    api = request('')
    version_node = next(node for node in api.iter() if node.tag.rsplit('}', 1)[-1] == 'version')
    version = {**version_node.attrib, **{node.tag.rsplit('}', 1)[-1]: node.text for node in version_node}}
    if [version.get(key) for key in ('major', 'minor', 'build')] != ['4', '5', '6']:
        raise SystemExit('Authenticated API is not reporting the reviewed Engine release')
    counts = {}
    configuration_ids = set()
    for collection, singular in [('vms', 'vm'), ('templates', 'template'), ('instancetypes', 'instance_type'),
                                  ('hosts', 'host'), ('storagedomains', 'storage_domain')]:
        data = request('/' + collection + '?max=1000')
        resources = [node for node in data if node.tag.rsplit('}', 1)[-1] == singular]
        counts[collection] = len(resources)
        if collection in ('vms', 'templates', 'instancetypes'):
            configuration_ids.update(node.get('id') for node in resources)
    database_ids = set(subprocess.check_output([
        '/usr/share/ovirt-engine/dbscripts/engine-psql.sh', '-XAt', '-c', 'SELECT vm_guid FROM vm_static;'],
        text=True, env={**os.environ, 'PGOPTIONS': '-c default_transaction_read_only=on'}).splitlines())
    if configuration_ids != database_ids:
        raise SystemExit('API VM/template/instance-type identities do not match the restored database')
    status = {'status': 'PASS', 'authenticated_api': True, 'tls_verified': True,
              'api_version': version, 'inventory_counts': counts,
              'api_configuration_ids_match_database': True,
              'clone_only_admin_password': True, 'production_credentials_unchanged': True,
              'host_coexistence_pending': True}
    (PRIVATE / 'authenticated-api-status.json').write_text(json.dumps(status, indent=2) + '\n')
    setup['authenticated_api_pending'] = False
    (PRIVATE / 'setup-status.json').write_text(json.dumps(setup, indent=2) + '\n')
    print(json.dumps(status))


if __name__ == '__main__':
    main()
