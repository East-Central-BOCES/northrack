#!/usr/bin/env python3
"""Keep the first-host API request inside the lifetime of its login token."""
import hashlib
import os
from pathlib import Path
import socket


TASK = Path('/usr/share/ansible/collections/ansible_collections/ovirt/ovirt/roles/'
            'hosted_engine_setup/tasks/bootstrap_local_vm/05_add_host.yml')
ORIGINAL = 'afd171bdb9a0fb12a25d288b2135c178096c56861712c8fa95beec0b984e3cf2'
BEFORE = '        reboot_after_installation: false\n      async: 1\n      poll: 0\n'
AFTER = '        reboot_after_installation: false\n        wait: false\n'


def main():
    if os.geteuid() or socket.gethostname() != 'el9d.rehearsal.test':
        raise SystemExit('Restricted to the disposable el9d deployment fixture')
    original = TASK.read_bytes()
    if hashlib.sha256(original).hexdigest() != ORIGINAL or original.count(BEFORE.encode()) != 1:
        raise SystemExit('The installed role differs from the reviewed build')
    backup = Path('/root/northrack-native-ha/05_add_host.original.yml')
    os.umask(0o077)
    with backup.open('xb') as stream:
        stream.write(original)
    updated = original.replace(BEFORE.encode(), AFTER.encode())
    TASK.write_bytes(updated)
    print(hashlib.sha256(updated).hexdigest())


if __name__ == '__main__':
    main()
