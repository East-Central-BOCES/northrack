#!/usr/bin/env python3
"""Test a guarded OVN-presence correction only on the isolated 4.5.6 Engine."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

from restore_engine_backup import PRIVATE, isolation

ORIGINAL_SHA = '008e4cc4c0b15f70b1eaf34ceebe3691c6a8cfbb79e5a7beac71ba9db7bc4e86'
PRESENT = 'ovn_central is defined and ovn_central is not none and ovn_central != omit and (ovn_central | string | trim | length > 0)'
TASK = Path('/usr/share/ovirt-engine/ansible-runner-service-project/project/roles/ovirt-provider-ovn-driver/tasks/configure.yml')


def corrected(text):
    before = 'cluster_switch == "ovs" or (ovn_central is defined)'
    second = '    - ovn_central is defined\n'
    if text.count(before) != 1 or text.count(second) != 1:
        raise ValueError('Unexpected OVN task structure; review instead of patching')
    return text.replace(before, 'cluster_switch == "ovs" or (' + PRESENT + ')').replace(second, '    - ' + PRESENT + '\n')


def main():
    if os.geteuid():
        raise SystemExit('Run as root inside the isolated rehearsal Engine')
    os.umask(0o077)
    isolation()
    if subprocess.check_output(['rpm', '-q', '--qf', '%{VERSION}-%{RELEASE}', 'ovirt-engine'], text=True) != '4.5.6-1.el9':
        raise SystemExit('Only the selected rehearsal release is supported')
    before = TASK.read_bytes()
    if hashlib.sha256(before).hexdigest() != ORIGINAL_SHA:
        raise SystemExit('Original packaged task differs; inspect before applying any correction')
    saved = PRIVATE / 'compat-patches'
    saved.mkdir(mode=0o700, exist_ok=True)
    backup = saved / 'ovn-configure-original.yml'
    if backup.exists():
        raise SystemExit('Patch backup exists; inspect before retrying')
    after = corrected(before.decode()).encode()
    backup.write_bytes(before)
    TASK.write_bytes(after)
    status = {'status': 'PASS', 'scope': 'isolated-engine-only', 'original_sha256': ORIGINAL_SHA,
              'patched_sha256': hashlib.sha256(after).hexdigest(),
              'purpose': 'Skip OVN configuration when the central address is absent, null, empty or omitted',
              'production_patch_approved': False}
    (saved / 'ovn-patch.json').write_text(json.dumps(status, indent=2) + '\n')
    print(json.dumps(status))


if __name__ == '__main__':
    main()
