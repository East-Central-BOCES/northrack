#!/bin/bash
# Continue the failed finalization of the newly created disposable old HA domain.
set -euo pipefail
umask 077
test "$(id -u)" = 0
test "$(hostname -f)" = nr-fullha-el8-21.rehearsal.test
test "$(cat /sys/class/net/eth0/address)" = 52:54:00:ec:83:21
test -z "$(ip -4 route show default)"
test "$(systemd-detect-virt --vm)" = kvm
test "$(getenforce)" = Enforcing
v=(virsh -c 'qemu:///system?authfile=/etc/ovirt-hosted-engine/virsh_auth.conf')
test -z "$("${v[@]}" list --all --name)"
test "$(systemctl show nr-fullha-old-native -p Result --value)" = exit-code
! systemctl is-active --quiet ovirt-ha-agent
! systemctl is-active --quiet ovirt-ha-broker
private=/root/nr-fullha-old
test ! -e "$private/finalization-started"
grep -F 'Copy configuration archive to storage' "$private/bootstrap.log" >/dev/null
grep -F "dd: failed to open '/var/tmp/localvmapar8o0b/" "$private/bootstrap.log" >/dev/null

local=/var/tmp/localvmapar8o0b
source=$local/images/84f8abd5-31ec-4c62-8130-521bb55c41e6/a613fae1-2b20-46ec-aa8a-c6d50851d24d
mount=/rhev/data-center/mnt/glusterSD/172.31.243.22:_nr-fullha-old
domain=2159376c-36e8-4a7d-a4d5-c0b9de62785b
target=$mount/$domain/images
configuration=$target/d345ea0f-84aa-4e59-9e9e-847cf1f1e237/4950b6b7-0ec5-4f2e-935d-09c6f6685ad8
metadata=$target/c6a52a68-2fab-404d-bbc2-3cd2e67249b6/5b5c6789-1099-48ee-ae0e-fccbca6c56ad
lockspace=$target/648fca9d-8bcb-46a4-ab92-4995660ac7b3/46060b00-66a4-4385-8053-9a6500b857ea
engine=$target/bf85b4bb-8e25-4267-bd03-a62838e3ff71/37b23dbc-e937-4c33-ac43-38e2eacf2033
archive=$local/4950b6b7-0ec5-4f2e-935d-09c6f6685ad8
test "$(findmnt -n -o SOURCE,FSTYPE --target "$mount")" = "172.31.243.22:/nr-fullha-old fuse.glusterfs"
grep -Fx "sdUUID=$domain" /etc/ovirt-hosted-engine/hosted-engine.conf >/dev/null
grep -Fx 'vmid=d5819af3-3013-4e66-80f9-0ecbd07874ac' /etc/ovirt-hosted-engine/hosted-engine.conf >/dev/null
grep -F 'volumeID:37b23dbc-e937-4c33-ac43-38e2eacf2033' /var/run/ovirt-hosted-engine-ha/vm.conf >/dev/null
test -f "$source"
test "$(stat -c %s "$archive")" = 20480
for disk in "$configuration" "$metadata" "$lockspace" "$engine"; do
    test -f "$disk"
    test "$(findmnt -n -o SOURCE --target "$disk")" = '172.31.243.22:/nr-fullha-old'
    cmp -n 4096 /dev/zero "$disk"
done
tar -tf "$archive" | sort | diff - <(printf '%s\n' broker.conf fhanswers.conf hosted-engine.conf version vm.conf)
qemu-img check -f qcow2 "$source"
touch "$private/finalization-started"
chgrp kvm "$archive"
chmod 0640 "$archive"
runuser -u vdsm -- test -r "$archive"
runuser -u vdsm -- dd bs=20480 count=1 oflag=direct if="$archive" of="$configuration"
cmp -n 20480 "$archive" "$configuration"
runuser -u vdsm -- dd bs=1M count=1024 oflag=direct if=/dev/zero of="$metadata"
echo 'HA archive and blank metadata initialized'

net=$local/ifcfg-eth0
cat > "$net" <<'CFG'
BOOTPROTO=none
DEVICE=eth0
HWADDR="52:54:00:ec:83:10"
ONBOOT=yes
TYPE=Ethernet
USERCTL=no
ZONE=public
IPADDR=172.31.243.10
PREFIX=24
GATEWAY=172.31.243.1
DEFROUTE=yes
IPV4_FAILURE_FATAL=no
IPV6INIT=no
NM_CONTROLLED=yes
CFG
cat > "$local/hosts.final" <<'HOSTS'
127.0.0.1 localhost localhost.localdomain
::1 localhost
172.31.243.10 ovirt-mgr.ecboces.org ovirt-mgr
172.31.243.21 nr-fullha-el8-21.rehearsal.test nr-fullha-el8-21
172.31.243.22 nr-fullha-el8-22.rehearsal.test nr-fullha-el8-22
172.31.243.23 nr-fullha-el8-23.rehearsal.test nr-fullha-el8-23
172.31.243.31 nr-fullha-el9-31.rehearsal.test nr-fullha-el9-31
HOSTS
chmod 0644 "$net" "$local/hosts.final"
LIBGUESTFS_BACKEND=direct virt-customize --no-network -a "$source" \
    --upload "$net:/etc/sysconfig/network-scripts/ifcfg-eth0" \
    --upload "$local/hosts.final:/etc/hosts" \
    --run-command 'chmod 0644 /etc/hosts /etc/sysconfig/network-scripts/ifcfg-eth0' \
    > "$private/finalization-disk.log" 2>&1
runuser -u vdsm -- qemu-img convert -n -f qcow2 -O raw -t none -T none "$source" "$engine"
runuser -u vdsm -- qemu-img compare -f qcow2 -F raw "$source" "$engine"
cp -a /etc/hosts "$private/hosts-before-finalization"
sed -i '/# temporary entry added by hosted-engine-setup for the bootstrap VM$/d' /etc/hosts
chmod 0644 /etc/hosts
test "$(getent ahostsv4 ovirt-mgr.ecboces.org | awk '{print $1}' | sort -u)" = 172.31.243.10
systemctl enable --now ovirt-ha-broker
for attempt in $(seq 1 5); do
    if hosted-engine --reinitialize-lockspace --force; then
        touch "$private/lockspace-initialized"
        break
    fi
    sleep 10
done
test -f "$private/lockspace-initialized"
systemctl enable --now ovirt-ha-agent
hosted-engine --set-maintenance --mode=none
echo 'Original Engine released to its new isolated Gluster lease'
