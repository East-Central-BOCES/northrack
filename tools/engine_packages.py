#!/usr/bin/env python3
"""Select all binary subpackages from one exact ovirt-engine source build."""
import re
import sys


def source_rpm(nvr):
    if not re.fullmatch(r'[0-9][a-zA-Z0-9._+-]*\.noarch', nvr):
        raise ValueError('Expected an exact Engine version-release.noarch')
    return 'ovirt-engine-' + nvr.removesuffix('.noarch') + '.src.rpm'


def select(rows, nvr):
    source = source_rpm(nvr)
    names = set()
    for row in rows.splitlines():
        fields = row.split()
        if len(fields) == 2 and fields[1] == source:
            if not re.fullmatch(r'ovirt-engine(?:-[a-z0-9-]+)?', fields[0]):
                raise ValueError('Unexpected Engine package name')
            names.add(fields[0])
    required = {'ovirt-engine', 'ovirt-engine-setup', 'ovirt-engine-setup-base',
                'ovirt-engine-setup-plugin-ovirt-engine', 'ovirt-engine-tools-backup'}
    if not required <= names:
        raise ValueError('Repository lacks required subpackages from the requested Engine build')
    return [name + '-' + nvr for name in sorted(names)]


def excluded(rows, nvr):
    source = source_rpm(nvr)
    result = set()
    for row in rows.splitlines():
        fields = row.split()
        if len(fields) != 2 or fields[1] == source:
            continue
        match = re.fullmatch(r'ovirt-engine-([0-9][a-zA-Z0-9._+-]*)\.src\.rpm', fields[1])
        if match:
            if not re.fullmatch(r'ovirt-engine(?:-[a-z0-9-]+)?', fields[0]):
                raise ValueError('Unexpected Engine package name')
            result.add(fields[0] + '-' + match.group(1) + '.noarch')
    return sorted(result)


if __name__ == '__main__':
    method = excluded if sys.argv[1] == '--excludes' else select
    print('\n'.join(method(sys.stdin.read(), sys.argv[-1])))
