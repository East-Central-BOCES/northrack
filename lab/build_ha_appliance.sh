#!/bin/bash
# Build the native HA appliance on the disposable north32 hypervisor.
set -euo pipefail
test "$(hostname -s)" = north32
export LIBVIRT_DEFAULT_URI=qemu:///system
base=/var/lib/libvirt/images/nr-engine-rehearsal
state=/var/lib/northrack-engine-rehearsal/ha-20261205
test "$(virsh domstate nr-engine-builder)" = 'shut off'
virsh domblklist nr-engine-builder --inactive | awk -v p="$base/builder.qcow2" '$1=="vda" && $2==p {found=1} END{exit !found}'
test ! -e "$base/ha-appliance-456.qcow2"
qemu-img convert -f qcow2 -O qcow2 "$base/builder.qcow2" "$base/ha-appliance-456.qcow2"
qemu-img check -f qcow2 "$base/ha-appliance-456.qcow2"
virt-customize --no-network -a "$base/ha-appliance-456.qcow2" --run "$(dirname "$0")/clean_ha_appliance.sh"
qemu-img check -f qcow2 "$base/ha-appliance-456.qcow2"
chown root:qemu "$base/ha-appliance-456.qcow2"
chmod 0440 "$base/ha-appliance-456.qcow2"
restorecon "$base/ha-appliance-456.qcow2"
sha256sum "$base/ha-appliance-456.qcow2" > "$state/ha-appliance-456.sha256"
