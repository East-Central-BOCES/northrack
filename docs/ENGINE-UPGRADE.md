# Engine upgrade rehearsal and production gate

## Verified baseline, 2026-12-04

The production Engine is 4.4.8.6 on CentOS Stream 8. Its self-hosted VM runs
on north33; north33, north34 and north36 are configured for hosted-engine HA.
The north-rack cluster and data centers report compatibility level 4.6,
which is distinct from the Engine package version. Managed hosts report EL8.
Native internal authentication extensions are present. The Engine CA expires
in October 2031; individual service certificates still need inventory.

A fresh scope-all backup was created and verified with engine-backup at
`/var/lib/ovirt-engine-backup/northrack-upgrade-20261204/engine.backup`.
Its SHA-256 is
`984feccca239fddf7b7dbb2c7fc99925f6fce61d3c15417e1a7b0e716ad74002`.
The backup contains credentials and database contents. The operator approved
an off-host copy in the local Sync workspace. It was copied to
`artifacts/engine-upgrade/20261204/engine.backup` outside this Git repository.
The local copy matched the source SHA-256 and has mode 0600 in a mode-0700
directory. Integrity verification and off-host retention are complete;
the isolated restore test remains pending.

## Rehearsal procedure

1. Verify the approved off-host backup hash. Collect service certificate dates,
   logical network and storage inventory, database sizes and backup versions.
2. After north32's deployment acceptance, create a dedicated libvirt network
   with no forwarding or physical uplink. Before booting a restored Engine,
   verify host firewall rules block production hosts, storage, management,
   DNS and BMC endpoints from that network. Keep package retrieval separate
   from the restored VM's production identity and credentials.
3. Build a compatible disposable Engine guest, restore the backup using the
   documented version-compatible procedure, and verify database inventory,
   identity, CA and local API. Preserve a powered-off checkpoint before upgrades.
4. Resolve signed EL8 Engine packages and dependencies for an intermediate
   release. Evaluate 4.5.6, which documents EL8 and EL9 support. Confirm actual
   package availability; the general resources.ovirt.org EL8 directory alone
   does not establish that the complete 4.5.6 set is available.
5. Upgrade the isolated copy, record timings and logs, then enroll an isolated
   EL9 host with the exact promoted VDSM packages. Use disposable Gluster
   storage and a test VM. Validate host deployment, management, migration
   capability and required compatibility levels. Include an EL8 representative
   to establish coexistence before relying on the bridge in production.
6. Rehearse rollback to the pre-upgrade checkpoint and restored backup.
   Retain evidence and the exact signed package set used for the rehearsal.

## Production gate

Official directory checks found `ovirt-engine-4.5.6-1.el8.noarch.rpm` in the
CentOS 8 Stream vault and `ovirt-engine-4.5.6-1.el9.noarch.rpm` in the CentOS
9 Stream virtualization SIG repository. Package presence is established;
dependency resolution, signature checks, backup restore, and compatibility
with the promoted VDSM build remain rehearsal gates.

Before cutover, present the proven release sequence, measured management
outage, old-host coexistence evidence, backup and rollback commands, and
proposed maintenance window. The production cutover follows that review.
Create a fresh backup for the window and verify it before changes.

The agreed topology keeps one self-hosted Engine managing the old and new
clusters. Host enrollment and Gluster pool/volume creation are explicit
operator steps. Moving production workloads and retiring the old cluster
are outside this plan. Locate Engine HA on the new cluster only at the stage
proven by the upgrade and storage rehearsal.

## Sources

- [oVirt upgrade guide](https://www.ovirt.org/documentation/upgrade_guide/)
- [oVirt 4.5.6 supported platforms](https://www.ovirt.org/release/4.5.6/)
- [oVirt 4.5.7 release packages](https://www.ovirt.org/release/4.5.7/)
- [EL8 archived Engine packages](https://vault.centos.org/8-stream/virt/x86_64/ovirt-45/Packages/o/)
- [EL9 virtualization SIG packages](https://mirror.stream.centos.org/SIGs/9-stream/virt/x86_64/ovirt-45/Packages/o/)
