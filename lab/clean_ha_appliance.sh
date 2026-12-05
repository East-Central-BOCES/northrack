#!/bin/bash
set -euo pipefail
test "$(rpm -q --qf '%{VERSION}-%{RELEASE}' ovirt-engine)" = 4.5.6-1.el9
test "$(rpm -q --qf '%{VERSION}-%{RELEASE}' ovirt-engine-setup)" = 4.5.6-1.el9
test ! -e /etc/pki/ovirt-engine/ca.pem
test ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf
test ! -e /root/northrack-engine-rehearsal/engine.backup
test -L /etc/systemd/system/ovirt-engine.service
test "$(readlink /etc/systemd/system/ovirt-engine.service)" = /dev/null
manifest=48c391a6126c9ac5bd1dd56a6f81759f741d7ee8d3ef8517d323d4acbbd9e893
python3 /opt/northrack-rehearsal/tools/accepted_set.py /var/lib/northrack-engine-rpms-456-complete "$manifest" engine
rm /etc/systemd/system/ovirt-engine.service
rm -f /etc/ssh/sshd_config.d/00-rehearsal.conf /etc/ssh/ssh_host_*
rm -f /home/labadmin/.ssh/authorized_keys
cloud-init clean --logs --seed --machine-id
# Keep a mount target for systemd's first-boot machine ID while the root is
# still read-only. D-Bus needs the generated ID before NetworkManager starts.
install -m 0444 /dev/null /etc/machine-id
# The packaged hosted-engine role appends to this appliance-owned file.
umask 077
printf '[environment:default]\n' > /root/ovirt-engine-answers
rm -f /etc/NetworkManager/system-connections/*.nmconnection /etc/sysconfig/network-scripts/ifcfg-lab0
printf '%s\n' localhost.localdomain > /etc/hostname
printf '127.0.0.1 localhost\n::1 localhost\n' > /etc/hosts
printf '# Isolated hosted-engine appliance\n' > /etc/resolv.conf
for cfg in /etc/yum.repos.d/*.repo; do
  if [[ ${cfg##*/} != northrack-engine-rehearsal.repo ]]; then
    mv "$cfg" "$cfg.disabled"
  fi
done
sed -i 's/^enabled=0$/enabled=1/' /etc/yum.repos.d/northrack-engine-rehearsal.repo
