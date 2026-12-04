#!/bin/bash
set -Eeuo pipefail
export LANG=C.UTF-8
cd /prov/northrack
(( EUID == 0 ))
install -d -m 0700 /etc/northrack
install -d -m 0755 /var/lib/northrack
exec 9>/var/lib/northrack/provision.lock
flock -n 9
state=/var/lib/northrack
trap 'result=$?; rm -f "$state/ready.json" "$state/provisioned.json"; printf "Provisioning failed with status %s. Inspect journalctl -u northrack-firstboot.service and restart the unit to retry.\n" "$result" >&2; exit "$result"' ERR
printf 'Provisioning credentials: %s\n' "$(id)"
. /etc/os-release
[[ "$ID/$VERSION_ID/$(uname -m)" == rocky/9.9/x86_64 ]]
test "$(getenforce)" = Enforcing
expected=$(cat /etc/northrack/source-commit)
test "$(git rev-parse HEAD)" = "$expected"
test -z "$(git status --porcelain)"
config=$(mktemp /etc/northrack/.host.XXXXXX)
python3 tools/discover_host.py > "$config"
python3 tools/storage.py "$config"
python3 tools/network.py "$config"
install -m 0600 "$config" /etc/northrack/host.json
rm -f "$config"
mapfile -t release < <(python3 - <<'PY'
import json
from pathlib import Path
release = json.loads(Path('deploy/release.json').read_text())
for key in ('manifest_sha256', 'archive_sha256', 'archive_url'):
    print(release[key])
PY
)
(( ${#release[@]} == 3 ))
manifest=${release[0]}
archive_hash=${release[1]}
url=${release[2]}
[[ "$manifest" =~ ^[a-f0-9]{64}$ && "$archive_hash" =~ ^[a-f0-9]{64}$ ]]
[[ "$url" == https://github.com/East-Central-BOCES/northrack/releases/download/* ]]
packages="$state/rpms-$manifest"
if [[ ! -d "$packages" ]]; then
    staging=$(mktemp -d "$state/.packages.XXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    curl --proto '=https' --proto-redir '=https' --location --fail --show-error \
        --retry 2 --retry-max-time 1800 --connect-timeout 15 --max-time 1800 \
        --output "$staging/packages.tar" "$url"
    printf '%s  %s\n' "$archive_hash" "$staging/packages.tar" | sha256sum --check -
    install -d "$staging/repository"
    tar --extract --file "$staging/packages.tar" --directory "$staging/repository" \
        --no-same-owner --no-same-permissions
    python3 tools/accepted_set.py "$staging/repository" "$manifest" host
    mv -T "$staging/repository" "$packages"
    rm -rf -- "$staging"
    trap - EXIT
fi
/bin/bash ./provision.sh --config /etc/northrack/host.json \
    --rpm-set "$packages" --manifest-sha256 "$manifest"
chronyc waitsync 30 0.1
python3 tools/check_host.py /etc/northrack/host.json
python3 tools/accepted_set.py "$packages" "$manifest" host
python3 - "$expected" "$manifest" <<'PY'
import datetime
import json
import os
from pathlib import Path
import sys
state = Path('/var/lib/northrack')
receipt = {'source_commit': sys.argv[1], 'manifest_sha256': sys.argv[2],
           'completed_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
temporary = state / '.ready.json'
temporary.write_text(json.dumps(receipt, indent=2) + '\n')
os.replace(temporary, state / 'ready.json')
PY
printf 'Northrack host ready\n'
