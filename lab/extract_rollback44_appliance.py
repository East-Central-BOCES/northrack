#!/usr/bin/env python3
"""Extract exactly one qcow2 from a signature-verified archived appliance."""
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import subprocess
import tarfile

from engine_upgrade_lab import STATE, run, sha256


NAME = 'ovirt-engine-appliance-4.4-20210826223909.1.el8.x86_64.rpm'


def main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise SystemExit('Restricted to the disposable north32 rehearsal hypervisor')
    os.umask(0o077)
    directory = STATE / 'rollback-44'
    source = directory / NAME
    published = (directory / 'SHA256SUMS').read_text()
    if f'{sha256(source)}  {NAME}' not in published.splitlines():
        raise RuntimeError('Appliance does not match the verified builder manifest')
    records = run('rpm', '-qpl', str(source)).stdout.splitlines()
    archives = [PurePosixPath(line) for line in records if line.endswith('.ova')]
    if len(archives) != 1 or '..' in archives[0].parts or not archives[0].is_absolute():
        raise RuntimeError('Expected one well-formed OVA in the signed RPM')
    member = str(archives[0]).lstrip('/')
    output = directory / 'verified-appliance.qcow2'
    partial = output.with_suffix('.partial')
    if output.exists() or partial.exists():
        raise RuntimeError('Appliance image is already staged')
    ova = directory / 'appliance.ova'
    with subprocess.Popen(['rpm2cpio', str(source)], stdout=subprocess.PIPE) as producer:
        with ova.open('xb') as stream:
            subprocess.run(['cpio', '--quiet', '-i', '--to-stdout', './' + member],
                           stdin=producer.stdout, stdout=stream, check=True, timeout=1200)
        producer.stdout.close()
        if producer.wait(timeout=30):
            raise RuntimeError('RPM payload extraction failed')
    with tarfile.open(ova, mode='r:*') as archive:
        candidates = []
        for entry in archive.getmembers():
            if entry.isfile() and entry.size > 10 * 1024**2:
                with archive.extractfile(entry) as stream:
                    if stream.read(4) == b'QFI\xfb':
                        candidates.append(entry)
        if len(candidates) != 1:
            raise RuntimeError('Expected one qcow2 disk in the verified OVA')
        with archive.extractfile(candidates[0]) as source_image, partial.open('xb') as target:
            shutil.copyfileobj(source_image, target, length=1024**2)
    run('qemu-img', 'check', '-f', 'qcow2', str(partial), timeout=120)
    partial.rename(output)
    print(f'{sha256(output)}  {output.name}', flush=True)


if __name__ == '__main__':
    main()
