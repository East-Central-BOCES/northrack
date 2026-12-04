#!/usr/bin/env bash
# Install only into the fresh, credential-free Engine rehearsal builder.
set -Eeuo pipefail
export LANG=en_US.UTF-8
(( EUID == 0 ))
[[ $(hostname -f) == engine-builder.rehearsal.test ]]
[[ $(cat /sys/class/net/lab0/address) == 52:54:00:ec:45:10 ]]
ip -4 -o address show dev lab0 | grep -q '172\.31\.240\.10/24'
source /etc/os-release
[[ $ID == rocky && $VERSION_ID == 9.9 && $(uname -m) == x86_64 ]]
[[ ! -e /etc/pki/ovirt-engine/ca.pem ]]
[[ ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf ]]
expected=${1:?Supply the independently reviewed package manifest SHA-256}
cache=/var/lib/northrack-engine-rpms-456-complete
code=/opt/northrack-rehearsal
python3 "$code/tools/accepted_set.py" "$cache" "$expected" engine
python3 - "$cache/manifest.json" <<'PY'
import json
import sys
manifest = json.load(open(sys.argv[1]))
core = [p for p in manifest['packages'] if p['source_rpm'].startswith('ovirt-engine-')
        and p['source_rpm'][13:14].isdigit()]
assert core and all(p['source_rpm'] == 'ovirt-engine-4.5.6-1.el9.src.rpm' for p in core)
PY
systemctl mask ovirt-engine.service
cat > /etc/yum.repos.d/northrack-engine-rehearsal.repo <<EOF
[northrack-engine-rehearsal]
name=Accepted Engine rehearsal packages
baseurl=file://$cache/rpms
enabled=0
gpgcheck=1
skip_if_unavailable=0
EOF
dnf -y --disablerepo='*' --enablerepo=northrack-engine-rehearsal \
    --setopt=install_weak_deps=False install ovirt-engine-4.5.6-1.el9.noarch
python3 "$code/tools/accepted_set.py" "$cache" "$expected" engine
[[ $(rpm -q --qf '%{VERSION}-%{RELEASE}' ovirt-engine) == 4.5.6-1.el9 ]]
[[ $(rpm -q --qf '%{VERSION}-%{RELEASE}' ovirt-engine-setup) == 4.5.6-1.el9 ]]
[[ $(systemctl is-enabled ovirt-engine.service) == masked ]]
! systemctl is-active --quiet ovirt-engine.service
python3 - "$expected" <<'PY'
import json
from pathlib import Path
import subprocess
import sys
packages = subprocess.check_output(['rpm', '-qa', '--qf', '%{NAME} %{VERSION}-%{RELEASE} %{ARCH}\n'], text=True)
Path('/var/lib/northrack-engine-builder-installed.json').write_text(json.dumps({
    'engine': '4.5.6-1.el9', 'manifest_sha256': sys.argv[1],
    'engine_service_masked': True, 'production_backup_present': False,
    'packages': sorted(packages.splitlines()),
}, indent=2) + '\n')
print('Fresh Engine builder installation passed; Engine is masked and unconfigured.')
PY
