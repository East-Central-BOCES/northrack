# Rocky deployment and new cluster readiness

The approved endpoint is a new north31/32/35 cluster ready to receive workloads
under the existing, upgraded self-hosted Engine. Workload migration is separate.
The operator owns alert rules, routing and alert-system integration outside
this project. This project provides health reports, transport and the recovery
runbook, and validates the reports during cluster recovery acceptance.

## Progress

- [x] North32 OS deployment, XFS mount and manual host-role pilot.
- [x] Confirm Engine 4.4.8.6 on CentOS Stream 8; old hosts run EL8.
- [x] Implement shared MAAS preseed and runtime discovery.
- [x] Promote code and a retained, verified package release.
- [x] Redeploy north32 through the shared automatic path.
- [x] Validate reboot, idempotency, and failure/retry behavior.
- [x] Inventory Engine baseline and create a verified Engine-local full backup.
- [x] Approve and retain the private off-host Engine recovery copy.
- [x] Boot a fresh Engine package builder on north32 and verify public access
  plus blocked connections to production services.
- [x] Accept and retain the exact Engine 4.5.6 rehearsal package set.
- [x] Restore the private backup's databases and files in isolation and
  reconcile its inventory against the backup recovery point.
- [x] Complete candidate Engine 4.5.6 setup on Rocky 9.9 and verify TLS,
  authenticated API access and preserved CA identity.
- [x] Enroll an isolated EL9 fixture with the exact promoted host package set;
  Engine reports it Up and managed-host checks pass.
- [x] Repeat fresh EL9 enrollment with automated LVM metadata preparation;
  its second preflight run makes no changes and all managed-host checks pass.
- [x] Verify an EL8 production-core fixture and EL9 fixtures remain Up together,
  with connected EL9 peers, under the documented lab-only control-port exception.
- [x] Verify old/new fixture coexistence and disposable VM storage, migration,
  guest reboot and graceful shutdown/start under the candidate Engine.
- [x] Retain a verified fresh candidate backup and all 1,022 accepted Engine
  RPMs off-host in the operator's local Sync directory.
- [x] Recover the standalone candidate from a cold disk copy, preserving
  inventory, CA identity and the running workload's boot ID/data witness.
- [x] Prepare the custom 4.5.6 HA appliance, disposable replica-three HA
  volume and unique deployment fixture for the native rehearsal.
- [x] Pass native bootstrap isolation, restore the candidate backup, and
  verify authenticated Engine API access, CA identity and fixture coexistence
  from the temporary management VM.
- [x] Complete the native hosted-engine restore and secondary HA enrollment,
  then exercise Engine failover with the running workload witness.
- [x] Restore the original production backup on Engine 4.4.8.6 and verify
  the authenticated inventory and original CA before and after a cold boot.
- [x] Time a fresh hosted-Engine replacement and assisted return in quarantine.
- [x] Save and validate the production hosted VM definition independently.
  During the timed replacement, both original OVF_STORE copies lost that
  definition. The known-good VM definition was used for the lab return.
- [ ] Review and stage the assisted rollback procedure for the production window.
- [ ] Rehearse restore and supported intermediate Engine upgrades in isolation.
- [ ] Review production maintenance window, measured outage and rollback.
- [ ] Perform approved Engine upgrade and verify the existing environment.
- [ ] Deploy north31 and north35 using the accepted shared release.
- [ ] Enroll the new hosts and configure their Gluster storage explicitly.
- [ ] Validate disposable VM storage, migration, restart and Engine HA.
- [ ] Archive the isolated rehearsal and retain its Engine packages before
  removing the lab domains for physical north32 enrollment.
- [x] Verify end-to-end TLS syslog transport to the selected collector.
- [x] Deliver the Gluster recovery runbook.
- [ ] Validate health reports during cluster disconnect/heal/recovery tests.

## Deployment contract

MAAS owns disks, formatting, mounts and network configuration. Shared custom
code discovers the two XFS mounts and VLAN 106 at runtime and never formats
data disks. A root systemd service runs after cloud-init and required mounts.
Only the promoted Git commit and package manifest are accepted. Download
retries are bounded, and provisioning failures require an explicit retry.
SSH remains available for diagnostics. Enrollment is a separate operation.

## Release and upgrade gates

Preserve production template backups before installing the shared image-scoped
preseed. Remove hostname overrides only after validating their replacement.
Record checksums, installed code revision, package receipt and service result.

The Engine upgrade must prove coexistence with EL8 production hosts and the
exact new EL9 VDSM package set. Evaluate 4.5.6 as an intermediate release.
Do not select 4.5.7 while relying on unsupported EL8 host coexistence. Restored
Engine VMs must be isolated from production hosts, storage, fencing and DNS.

Monitoring uses TLS syslog, one-minute reports and missing-report detection
after three minutes. The receiver is `10.10.40.48:6514`, with encryption-only
TLS, certificate validation disabled and no client certificate. The operator
handles alerting outside this context. Receiver delivery is confirmed.
Recovery requires observed healthy peers, bricks, heal connections and backlog status.

## Evidence from December 4

Production rollback copies are under
`/var/snap/maas/common/deployment-rollbacks/20261204T180352Z` on MAAS.
The active shared template has SHA-256
`d6062acd87c1b0dd502d0b2ccc8fe36ef6477e18bddd7212f1afd6a90483ae27`
and pins source `2bda4e4bfe1fba2a2e5691b4960d4282c7fd731f`.
The old hostname templates are outside the template search directory.

Native MAAS generated BIOS/GPT reserved partitions correctly; runtime discovery
accepted its mounted XFS partitions. The initial boot service had an ordering
cycle with multi-user.target. The corrected unit is enabled under
cloud-init.target and passed the actual enabled boot graph validation.

North32's clean deployment automatically completed the host role as root under
SELinux initrc_t, with 29 tasks OK, 13 changes and zero failures. All host checks
passed, including time synchronization, KVM, explicit qemu:///system access,
firewall zones, MTU, XFS mounts and brick contexts. The retained set of 1,014
RPMs matched manifest
`3752793e6745b1ada9cc092831934556f0cfd65338dcf40d2b70ec87270a6edd`.
The readiness receipt is `/var/lib/northrack/ready.json`.

Missing-mount, altered-RPM and unavailable-release cases were rejected in private
mount namespaces without changing the live mounts or readiness receipt. A
preflight rerun was interrupted and stayed stopped without a readiness receipt;
an explicit retry succeeded with 24 tasks OK, zero changes and zero failures.
Post-provision reboot acceptance passed with all host checks healthy. The
first-boot service skipped the completed job because the readiness receipt
was present. Both XFS filesystems retained 512-byte inodes and their UUIDs.

Promoted deployment source `2bda4e4bfe1fba2a2e5691b4960d4282c7fd731f`
to `main` and release `rocky9-deployment-20261204`. The accepted package
asset is published under `rocky9-host-rpms-20261204`. The production preseed
pins that accepted code revision. The separate monitoring additions remain
on the modernization branch pending live integration acceptance.

The monitoring implementation and parser tests are prepared for the later
cluster integration. The TLS forwarder is configured on north32. Collector
connectivity was restored and a TLS 1.2 handshake and established rsyslog
connection were verified. The operator confirmed receipt of transport event
`northrack-transport-20261204T224417Z` with its JSON payload intact. Alert
processing is operator-owned. Live cluster fault/recovery report acceptance remains pending.
The cluster health timer is not enabled before topology acceptance. See
`docs/MONITORING.md` and `docs/ENGINE-UPGRADE.md` for the remaining gates.
The operational steps are in `docs/GLUSTER-RECOVERY-RUNBOOK.md`. Its targeted
SHD procedure follows the lab-tested repair and requires physical-cluster
acceptance before production use.

The isolated Engine builder accepted 1,022 signed RPMs. All core Engine
binaries, including setup, backup, proxies and the Python library, come from
`ovirt-engine-4.5.6-1.el9.src.rpm`. The accepted manifest SHA-256 is
`48c391a6126c9ac5bd1dd56a6f81759f741d7ee8d3ef8517d323d4acbbd9e893`.
It is retained in the builder at `/var/lib/northrack-engine-rpms-456-complete`.
Earlier probes were rejected or stopped without installing Engine packages.

The local-only Engine installation passed. A separate quarantine VM restored
the approved backup in 34.5 seconds, with 26 shared configuration records, all 3 hosts and all
7 storage domains. The extra VM now in production was created after the
backup. A cold restored checkpoint is retained before application setup.
The rehearsal identified legacy RC2 PKCS#12 encryption; all 11 copied bundles
were converted to AES with their certificate/key/chain/key-alias identities
verified. Setup also requires an explicit certificate-renewal choice. These
findings are recorded in `docs/ENGINE-UPGRADE.md`; no production PKI or Engine
configuration was changed.

The restored Engine now runs 4.5.6-1.el9. Setup and certificate renewal
completed; the original CA certificate, public key and subject are unchanged.
The API passed both unauthenticated readiness and authenticated TLS checks.
The shared configuration table contains 19 VMs, 2 templates and 5 instance
types. All their API identities match the restored database. The environment
still needs exact old/new-host coexistence and hosted-engine HA/rollback
rehearsal before a production maintenance procedure can be approved.

## Host compatibility evidence

The isolated `nr-compat-el9a` fixture passed promoted provisioning and all
standalone readiness checks. Engine 4.5.6 then enrolled it successfully in
the separate `nr-compat-el9` cluster at compatibility level 4.7 using the
advertised `Intel Haswell Family` CPU profile. Engine reports it Up and
reports VDSM `4.50.6.1-1.el9`. Installed libvirt is `11.10.0-19.el9_9`, QEMU
is `10.1.0-24.el9_9.1`, and Gluster is `11.1-1.el9s`.

The test identified two corrections: standard LVM devices-file metadata
initialization for the no-VG case, and an OVN deployment guard that must skip
an absent central address. The OVN correction is checksum-guarded, backed up,
and applied only to the copied Engine. Four guard regressions passed in its
actual Ansible/Jinja environment. It is a candidate correction for review,
not a production Engine change.

All managed-host checks now pass, including storage/firewall/MTU retention.
Post-enrollment libvirt requires VDSM authentication, so `check_host.py`
provides an explicit `--engine-managed` mode. The standalone mode remains
the default. Production deployment assets and the live Engine were not
changed during this test.

The second fresh EL9 fixture, `nr-compat-el9b`, also passed promoted
provisioning, enrolled Up in the isolated Engine, and passed every managed
host check. The new operator-controlled LVM enrollment preflight initialized
only the missing native identity metadata on its first run. Its repeat run
reported zero changes. Both runs reported no formatting. This correction is
validated independently of the first fixture's earlier manual repair.

Read-only production inventory confirmed north33's exact Rocky 8.4 core
versions. Archived oVirt Node media differs in libvirt/kernel and was not
accepted as an exact representative. A fresh credential-free Rocky 8.4
builder is now available. Its legacy package probe resolved 722 retained
RPMs; all publisher signatures and pinned core source versions passed.
The accepted legacy manifest is
`1db8a69d27c210b2ce817e767ce901f6f3c127629e147804a865723421d1b35e`.
The core installation passed. A separate full host set, including the
production oVirt host/hosted-engine package versions, then passed 1,056 RPM
signature checks and installation. Its manifest is
`86e3c6738b39baa7003fc722a92ac514ddbb050c3105ae2848a97b3e2d66267a`.
The cold quarantine copy booted the production kernel and passed its OS,
SELinux, KVM, clock and isolation checks. These are fixture package sets,
not production deployment releases. Legacy enrollment passed at cluster level
4.6 while the EL9 fixtures use 4.7. Disposable VM operations,
hosted-engine HA and rollback remain acceptance items. Sanitized EL9
receipts and the public legacy RPM manifest are retained in the local Sync
evidence directory alongside the earlier backup evidence.

The final state check caught a delayed EL9 failure after its initial Up result:
Engine automatically probed the second Gluster host by its management FQDN,
where the deployment firewall blocked Gluster. A lab-only rule now allows
TCP 24007 only between the two EL9 peer management addresses. The broad
public Gluster service remains disabled. All three fixtures then stayed Up
for 60 seconds and both EL9 peers reported connected membership. A bounded
listener test proved brick port 55000 is reachable through the storage VLAN
and blocked through management; the listener stopped and wrote no storage data.
This control exception is a candidate for the explicit cluster configuration
procedure, not a promoted production firewall change. Subsequent volume and
workload acceptance is recorded below.

## Disposable workload acceptance

The next phase passed on north32's isolated lab. A third EL9 fixture used the
same promoted source and accepted host RPMs. The three EL9 registrations now
use a separate `nr-compat-workload` data center/cluster; the legacy fixture
remains in its original lab data center and was not assigned the new storage.
The replica-three `nr-compat-vm` volume uses all three storage-VLAN addresses
and the disposable SSD brick subdirectories. No provisioning format flag or
physical disk layout changed.

The Rocky 9.9 workload passed boot, a 4 MiB fsynced file write, live migration
from el9a to el9b and el9c, a guest reboot, and graceful shutdown/start back on
el9a. Every data check matched the independently calculated SHA-256. Migration
preserved the guest boot ID; the reboot and shutdown/start each changed it.
Actual QEMU options are `cache=none`, `error_policy=stop`, `io=threads`, using
qcow2 over the mounted Gluster filesystem and machine `pc-q35-rhel8.6.0`.

All four old/new fixtures remained Up. The storage domain is Active, each EL9
host has two connected peers, and all nine self-heal clients are connected.
Backlog and split-brain counts are zero on every replica. No network faults
were injected. This proves the tested software/lifecycle behavior on nested
VMs on one physical host; physical fault-domain acceptance, Engine HA,
rollback and live monitoring acceptance remain gates. The workload is left
running on el9a with its data witness for subsequent management rehearsal.

Volume setup now validates storage-address aliases on every peer, following a
stopped attempt that exposed asymmetric registration. Empty failed-create
metadata was retained at `nr-compat-vm.failed-create1` on el9a. The initial
key-generation permission failure was resolved with a canonical SSH path,
and a libvirt weak-reference diagnostic was corrected before explicitly
continuing the same VM/data witness. No partial job was recorded as complete.

## Candidate recovery checkpoint, 2026-12-05

After the requested 45-minute pause, the running workload still matched its
recorded boot ID and data hash. A fresh candidate scope-all backup passed
native verification. That backup, inventory/witness records and an archive
of the 1,022 accepted Engine RPMs are retained in the local Sync directory at
`artifacts/engine-upgrade/20261205/`. Both large files matched their source
SHA-256 after transfer. The original production backup remains unchanged.

The isolated standalone Engine then shut down gracefully. The lab created
and checked a flattened disk copy, booted that copy using the same isolated
domain identity, and verified API readiness, exact inventory IDs, the same
CA and all four compatibility fixtures Up. The exercise passed in 369.9
seconds. At all four observation points, the workload's boot ID and 4 MiB
data witness were unchanged. Its original Engine overlay is preserved; the
running candidate now uses `candidate-recovery-20261205.qcow2`.

The post-recovery acceptance check passed all managed-host checks, the Active
storage domain, nine connected self-heal clients and zero backlog/split-brain
entries. Both receipts are retained alongside the new Sync recovery material.

This checks the candidate's cold-copy recovery and continued workload
operation during a management outage. Native hosted-engine failover and
recovery to an actual 4.4 Engine are still open. Installed-role inspection
identified appliance version, HA storage capacity, deployment-host identity
and temporary-network isolation prerequisites; these are recorded in
`docs/ENGINE-UPGRADE.md`. No production Engine, HA agent or storage was
changed by this exercise.
