#!/bin/bash
# Prepare the signature-verified 4.4 appliance for the old hosted-Engine lab.
set -euo pipefail
umask 077
test "$(id -u)" = 0
test "$(hostname -s)" = north32
root=/var/lib/northrack-engine-rehearsal
case_dir=$root/full-handoff
media=$root/rollback-44
source=$media/verified-appliance.qcow2
image=$case_dir/old-ha-appliance.qcow2
test -d "$case_dir"
test ! -e "$image"
test ! -e "$image.partial"
test -s "$source"
(cd "$media" && sha256sum -c SHA256SUMS >/dev/null)
qemu-img check "$source" >/dev/null
work=$(mktemp -d "$case_dir/build.XXXXXXXX")
trap 'rm -r -- "$work"' EXIT
install -d "$work/nr-old-appliance"
cp -a "$media/packages" "$media/publisher.key" "$work/nr-old-appliance/"
cat > "$work/configure.sh" <<'GUEST'
#!/bin/bash
set -euo pipefail
cd /root/nr-old-appliance
test ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf
test "$(rpm -q --qf '%{VERSION}-%{RELEASE}' ovirt-engine)" = 4.4.8.5-1.el8
fingerprint=$(gpg --batch --with-colons --show-keys publisher.key | awk -F: '$1=="fpr" && !seen++ { print $10 }')
test "$fingerprint" = 31A5D7837FAD7CB286CD3469AB8C4F9DFE590CB7
rpmkeys --import publisher.key
list=$(rpm -qa --qf '%{NAME} %{SOURCERPM}\n' | awk '$2=="ovirt-engine-4.4.8.5-1.el8.src.rpm"{ print $1 }')
mapfile -t names <<< "$list"
test "${#names[@]}" = 18
rpms=()
for name in "${names[@]}"; do
 p="$PWD/packages/$name-4.4.8.6-1.el8.noarch.rpm"
 test -f "$p"
 rpmkeys --checksig "$p" | grep -F 'signatures OK' >/dev/null
 rpms+=("$p")
done
dnf -y --disablerepo='*' --disableplugin=versionlock --setopt=localpkg_gpgcheck=1 \
    --setopt=install_weak_deps=False install "${rpms[@]}"
for name in "${names[@]}"; do
 test "$(rpm -q --qf '%{VERSION}-%{RELEASE}' "$name")" = 4.4.8.6-1.el8
done
test ! -e /etc/ovirt-engine/engine.conf.d/10-setup-database.conf
# The role appends to the stock answers file during bootstrap.
test -f /root/ovirt-engine-answers || install -m 0600 /dev/null /root/ovirt-engine-answers
cloud-init clean --logs
truncate -s 0 /etc/machine-id
ln -sf /etc/machine-id /var/lib/dbus/machine-id
rm -f /etc/ssh/ssh_host_*
cd /
rm -r /root/nr-old-appliance
GUEST
qemu-img convert -f qcow2 -O qcow2 "$source" "$image.partial"
LIBGUESTFS_BACKEND=direct virt-customize --no-network -a "$image.partial" \
    --copy-in "$work/nr-old-appliance:/root" --run "$work/configure.sh" \
    > "$case_dir/old-appliance-build.log" 2>&1
qemu-img check "$image.partial"
mv "$image.partial" "$image"
(cd "$case_dir"; sha256sum old-ha-appliance.qcow2 > old-ha-appliance.sha256)
ovf=master/vms/3cebb2f7-096a-40ca-a41b-5d9ccffa8d29/3cebb2f7-096a-40ca-a41b-5d9ccffa8d29.ovf
disk=images/84f8abd5-31ec-4c62-8130-521bb55c41e6/a613fae1-2b20-46ec-aa8a-c6d50851d24d
mkdir -p "$work/$(dirname "$ovf")" "$work/$(dirname "$disk")"
tar --occurrence=1 -xOf "$media/appliance.ova" "$ovf" > "$work/$ovf"
ln "$image" "$work/$disk"
# The old role unpacks under a private umask. Give its qemu process search
# access through the archive directories while retaining private media files.
directories=(master master/vms "$(dirname "$ovf")" images "$(dirname "$disk")")
for directory in "${directories[@]}"; do chmod 0755 "$work/$directory"; done
tar --sparse --no-recursion --mode='u+rwX,go+rX,go-w' -C "$work" -cf - "${directories[@]}" "$ovf" "$disk" \
    | gzip -1 > "$case_dir/old-ha-appliance.ova.partial"
mv "$case_dir/old-ha-appliance.ova.partial" "$case_dir/old-ha-appliance.ova"
(cd "$case_dir"; sha256sum old-ha-appliance.ova > old-ha-appliance.ova.sha256)
echo 'Verified unconfigured 4.4.8.6 appliance prepared'
