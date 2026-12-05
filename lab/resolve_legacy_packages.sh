#!/usr/bin/env bash
# Resolve the production core versions without installing host workloads.
set -Eeuo pipefail
export LANG=C.UTF-8
source /etc/os-release
[[ $EUID == 0 && $ID == rocky && $VERSION_ID == 8.4 && $(hostname -s) == el8-builder ]]
mode=${1:-core}
case "$mode" in
    core) output=/var/lib/northrack-legacy-packages ;;
    full-host) output=/var/lib/northrack-legacy-host-packages ;;
    *) echo 'Usage: resolve_legacy_packages.sh [core|full-host]' >&2; exit 2 ;;
esac
[[ ! -e "$output" ]] || { echo 'Probe state exists; inspect before explicit retry.' >&2; exit 1; }
install -d -m 700 "$output"
exec > >(tee "$output/resolution.log") 2>&1
install -d -m 755 "$output/repos" "$output/rpms"
cat > "$output/repos/archive.repo" <<'REPOS'
[nr-base]
name=Rocky 8.4 BaseOS archive
baseurl=https://dl.rockylinux.org/vault/rocky/8.4/BaseOS/x86_64/os/
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-rockyofficial
[nr-appstream]
name=Rocky 8.4 AppStream archive
baseurl=https://dl.rockylinux.org/vault/rocky/8.4/AppStream/x86_64/os/
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-rockyofficial
[nr-powertools]
name=Rocky 8.4 PowerTools archive
baseurl=https://dl.rockylinux.org/vault/rocky/8.4/PowerTools/x86_64/os/
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-rockyofficial
[nr-ovirt]
name=oVirt 4.4 archive
baseurl=https://resources.ovirt.org/pub/ovirt-4.4/rpm/el8/
gpgkey=https://resources.ovirt.org/pub/keys/RPM-GPG-ovirt-v3
module_hotfixes=1
[nr-advanced]
name=CentOS 8.4 Advanced Virtualization archive
baseurl=https://vault.centos.org/8.4.2105/virt/x86_64/advanced-virtualization/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Virtualization
module_hotfixes=1
[nr-gluster]
name=CentOS 8.4 Gluster 8 archive
baseurl=https://vault.centos.org/8.4.2105/storage/x86_64/gluster-8/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Storage
module_hotfixes=1
[nr-centos-ovirt]
name=CentOS 8.4 oVirt 4.4 archive
baseurl=https://vault.centos.org/8.4.2105/virt/x86_64/ovirt-44/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Virtualization
module_hotfixes=1
[nr-nfv]
name=CentOS 8.4 Open vSwitch archive
baseurl=https://vault.centos.org/8.4.2105/nfv/x86_64/openvswitch-2/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-NFV
module_hotfixes=1
REPOS
if [[ $mode == full-host ]]; then
    cat >> "$output/repos/archive.repo" <<'REPOS'
[nr-opstools]
name=CentOS 8.4 collectd archive
baseurl=https://vault.centos.org/8.4.2105/opstools/x86_64/collectd-5/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-OpsTools
[nr-ceph]
name=CentOS 8.4 Ceph Pacific archive
baseurl=https://vault.centos.org/8.4.2105/storage/x86_64/ceph-pacific/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Storage
[nr-openstack]
name=CentOS 8.4 OpenStack Victoria archive
baseurl=https://vault.centos.org/8.4.2105/cloud/x86_64/openstack-victoria/
gpgkey=https://www.centos.org/keys/RPM-GPG-KEY-CentOS-SIG-Cloud
module_hotfixes=1
REPOS
fi
dnf=(dnf --setopt="reposdir=$output/repos" --setopt=timeout=20 --setopt=retries=2
     --setopt=gpgcheck=1 --setopt=skip_if_unavailable=False --setopt=install_weak_deps=False)
"${dnf[@]}" -y --disablerepo='*' --enablerepo=nr-base,nr-appstream,nr-powertools install dnf-plugins-core
"${dnf[@]}" -q repoquery --available --archlist=x86_64,noarch \
    --qf '%{name} %{version}-%{release} %{arch} %{sourcerpm}' '*' > "$output/available.txt"
# Pin all binaries from the three core source builds, including dependencies.
/usr/libexec/platform-python - "$output" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
expected = {'vdsm': 'vdsm-4.40.80.6-1.el8.src.rpm',
            'libvirt': 'libvirt-7.0.0-14.1.el8.src.rpm',
            'qemu-kvm': 'qemu-kvm-5.2.0-16.el8.src.rpm'}
exclusions = set()
seen = set()
for line in (root / 'available.txt').read_text().splitlines():
    name, nvr, arch, source = line.split()
    for family, exact in expected.items():
        if source.startswith(family + '-') and source[len(family) + 1:len(family) + 2].isdigit():
            if source == exact:
                seen.add(family)
            else:
                exclusions.add(name + '-' + nvr + '.' + arch)
if seen != set(expected):
    raise SystemExit('Exact production core source builds are absent: ' + str(set(expected) - seen))
(root / 'exclusions.txt').write_text('\n'.join(sorted(exclusions)) + '\n')
PY
excludes=()
while IFS= read -r item; do [[ -z $item ]] || excludes+=("--exclude=$item"); done < "$output/exclusions.txt"
packages=(vdsm-4.40.80.6-1.el8.x86_64 vdsm-gluster-4.40.80.6-1.el8.x86_64
          libvirt-daemon-7.0.0-14.1.el8.x86_64 qemu-kvm-5.2.0-16.el8.x86_64
          kernel-core-4.18.0-305.7.1.el8_4.x86_64 kernel-modules-4.18.0-305.7.1.el8_4.x86_64
          glusterfs-server-8.6-1.el8.x86_64 python3-libvirt-7.0.0-1.el8.x86_64
          ovirt-openvswitch-2.11-1.el8.noarch ovirt-python-openvswitch-2.11-1.el8.noarch
          openvswitch2.11-2.11.3-90.el8.x86_64 python3-openvswitch2.11-2.11.3-90.el8.x86_64)
if [[ $mode == full-host ]]; then
    packages+=(ovirt-host-4.4.8-1.el8.x86_64 ovirt-hosted-engine-ha-2.4.8-1.el8.noarch
               ovirt-hosted-engine-setup-2.5.3-1.el8.noarch
               ovirt-openvswitch-ovn-2.11-1.el8.noarch ovirt-openvswitch-ovn-common-2.11-1.el8.noarch
               ovirt-openvswitch-ovn-host-2.11-1.el8.noarch)
fi
printf '%s\n' "${packages[@]}" > "$output/requested.txt"
"${dnf[@]}" "${excludes[@]}" --best download --resolve --alldeps --destdir "$output/rpms" "${packages[@]}"
"${dnf[@]}" -y "${excludes[@]}" --best install --downloadonly --downloaddir "$output/transaction-rpms" "${packages[@]}"
echo 'Resolution completed. RPM signatures, retained manifest, and installation remain separate gates.'
