#!/bin/bash
# Run only in the verified EL8 temporary Engine VM.
set -euo pipefail
umask 077
test "$(id -u)" = 0
test "$(hostname -f)" = ovirt-mgr.ecboces.org
test "$(rpm -q --qf '%{VERSION}-%{RELEASE}' ovirt-engine)" = 4.4.8.6-1.el8
test -e /sys/class/net/eth0/address
test "$(cat /sys/class/net/eth0/address)" = 52:54:00:ec:83:10
ip -4 -o addr show dev eth0 | grep -q '192\.168\.222\.'
test ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf
root=/root/nr-fullha-old-engine-rpms
cd "$root"
sha256sum -c SHA256SUMS >/dev/null
fingerprint=$(gpg --batch --with-colons --show-keys publisher.key | awk -F: '$1=="fpr" && !seen++ { print $10 }')
test "$fingerprint" = 31A5D7837FAD7CB286CD3469AB8C4F9DFE590CB7
rpmkeys --import publisher.key
for f in packages/*.rpm; do rpmkeys --checksig "$f" | grep -q 'signatures OK'; done
test ! -e /root/nr-fullha-original-engine-repos
mv /etc/yum.repos.d /root/nr-fullha-original-engine-repos
install -d -m 0755 /etc/yum.repos.d
cat > /etc/yum.repos.d/nr-fullha-retained.repo <<'REPO'
[nr-fullha-retained]
name=Retained Engine appliance RPMs for isolated rehearsal
baseurl=file:///root/nr-fullha-old-engine-rpms/packages
enabled=1
gpgcheck=1
skip_if_unavailable=0
module_hotfixes=1
REPO
restorecon -RF /etc/yum.repos.d
dnf -q --disablerepo='*' --enablerepo=nr-fullha-retained makecache
