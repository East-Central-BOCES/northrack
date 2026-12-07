# Engine upgrade rehearsal and production gate

## Verified baseline, 2026-12-04

The production Engine is 4.4.8.6 on CentOS Stream 8. Its self-hosted VM runs
on north33; north33, north34 and north36 are configured for hosted-engine HA.
The north-rack cluster and data centers report compatibility level 4.6,
which is distinct from the Engine package version. Managed hosts report EL8.
Native internal authentication extensions are present. The Engine CA expires
in October 2031. The Engine and Apache service certificates expire on
June 9, 2027; preserve their renewal as a separate operational requirement.

A fresh scope-all backup was created and verified with engine-backup at
`/var/lib/ovirt-engine-backup/northrack-upgrade-20261204/engine.backup`.
Its SHA-256 is
`984feccca239fddf7b7dbb2c7fc99925f6fce61d3c15417e1a7b0e716ad74002`.
The backup contains credentials and database contents. The operator approved
an off-host copy in the local Sync workspace. It was copied to
`artifacts/engine-upgrade/20261204/engine.backup` outside this Git repository.
The local copy matched the source SHA-256 and has mode 0600 in a mode-0700
directory. Integrity verification and off-host retention are complete;
the isolated database restore, candidate EL9 application startup and
authenticated API checks have now passed. Exact host coexistence,
hosted-engine HA and the production upgrade/rollback sequence remain gates.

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
   does not establish that the complete 4.5.6 set is available. The documented
   in-place path first updates 4.4 to its latest release. Upstream change
   2072881 separately enabled restoring 4.4 backups into 4.5. Rehearse that
   migration path with the exact 4.4.8.6 backup before deciding whether it
   replaces the in-place sequence. Package installation alone proves neither
   restoration nor compatibility with the currently deployed hosts.
5. Upgrade the isolated copy, record timings and logs, then enroll an isolated
   EL9 host with the exact promoted VDSM packages. Use disposable Gluster
   storage and a test VM. Validate host deployment, management, migration
   capability and required compatibility levels. Include an EL8 representative
   to establish coexistence before relying on the bridge in production.
6. Rehearse rollback to the pre-upgrade checkpoint and restored backup.
   Retain evidence and the exact signed package set used for the rehearsal.

## Fresh package builder on north32

`lab/engine_upgrade_lab.py` creates the dedicated fresh Rocky 9.9 builder
`nr-engine-builder` using a checksum-pinned official cloud image. It contains
no production backup, credentials, or Engine identity. Its NAT network is
`nr-engine-build` (`nrebuild0`, `172.31.240.0/24`). A separate nftables guard
blocks private destination networks and connections initiated toward the
hypervisor. Public HTTPS succeeded; TCP probes to the production Engine,
MAAS, a production storage endpoint, and the hypervisor's SSH port failed.
The private-destination drop counter increased during the probes.

The restore network is `nr-engine-quarantine` (`nrequar0`,
`172.31.241.0/24`) with no forwarding, DHCP, DNS, or physical uplink. Its
additional firewall guard blocks forwarding and host access. No restored
Engine has been booted or given the production backup at this stage.

The initial builder launch failed because restrictive creation permissions
prevented QEMU from traversing the image directory. The helper now sets the
directory to root:qemu 0750 and the writable disk to root:qemu 0660 explicitly.
Manual correction started the VM; cloud-init completed without errors.
The original preparation unit remains failed as an accurate record of that
attempt. Do not rerun the helper over partial or existing resources: it
deliberately stops rather than replacing them.

The private operator key stays on north32 under
`/var/lib/northrack-engine-rehearsal/`. Neither VM nor either rehearsal
network is configured to autostart. The nftables guard is runtime state;
after any host reboot, re-establish and verify it before starting lab VMs.
Never attach a restored Engine disk to the NAT builder network. Before
copying the backup, verify the restore VM has only the quarantine NIC, no
default route or external DNS, and cannot contact production endpoints.

The first bounded package probe selected core Engine 4.5.6 but setup and
proxy subpackages from 4.5.7. It was stopped before installation. Its
`/var/lib/northrack-engine-rpms-456` directory is diagnostic output, not an
approved rehearsal set.

The second probe established that DNF's download dependency walker can still
retrieve newer versions alongside explicitly requested subpackages. It was
also stopped before installation. Neither earlier directory is accepted.

The third probe's source-build guard rejected `python3-ovirt-engine-lib`
4.5.7. Querying only `ovirt-engine*` missed a binary from the same source
build whose name starts with `python3-`. No acceptance receipt was written
and no Engine installation occurred. The final selection queries all binary
names and filters by source build rather than package-name prefix.

The corrected `nr-engine-package-complete.service` runs the repository verifier
with the exact request `4.5.6-1.el9.noarch`. The verifier selects all binary
subpackages from `ovirt-engine-4.5.6-1.el9.src.rpm` and rejects downloads
from a different core Engine source build. It also excludes all other core
Engine builds during both dependency resolution passes. Independently versioned projects
such as DWH retain their own version numbers and are recorded in the manifest.
The corrected output is `/var/lib/northrack-engine-rpms-456-complete`. A download
alone is not acceptance: require a completed signature check, manifest and
`ACCEPTED` receipt, then review the resolved component versions before
installing. Do not promote this rehearsal set as a deployment release.

Package acceptance completed: 1,022 RPM signatures verified, no signature
failures, and only `ovirt-engine-4.5.6-1.el9.src.rpm` among core Engine source
builds. The accepted manifest SHA-256 is
`48c391a6126c9ac5bd1dd56a6f81759f741d7ee8d3ef8517d323d4acbbd9e893`.
This establishes package integrity and availability, not Engine compatibility.

`lab/install_engine_builder.sh` requires a reviewed manifest hash, verifies
every retained file, installs only from the local accepted repository, and
keeps the unconfigured Engine service masked. `lab/engine_restore_vm.py`
then requires that installation receipt and the isolation guards, shuts the
builder down, makes a standalone cold disk copy, and boots the copy on the
quarantine network with no gateway or external DNS. Its production FQDN is
mapped only inside the clone. Copying the private backup remains a separate
step after verifying the running clone's actual isolation.

Read-only production inventory for restoration comparison: 27 shared VM configuration records,
3 host records and 7 storage-domain records. These are database inventory
counts, including records that may not represent running resources.

## Isolated restore evidence

The fresh local-only Engine installation passed and retained all 1,022
accepted RPMs. Engine remained masked and unconfigured until the quarantine
guest passed its live isolation checks. The final cloud-init seed completed
with no errors or recoverable warnings. Empty DNS lists were rejected by
cloud-init's network parser, so the seed omits DNS and route declarations;
it also clears resolv.conf and disables IPv6 router advertisements through
sysctl. The installed guest had no default route, external DNS or reachable
production/public test endpoints before the private backup was copied.

The private backup was SHA-256 verified on north32 and again in the guest.
Engine 4.5.6's backup tool verified and restored all included databases and
files in 34.5 seconds. Inventory was 26 shared configuration records, 3 hosts and 7 storage
domains. All VM identities matched production except a test VM created at
21:37 UTC, after the source backup's 18:08 UTC timestamp. This difference
matches the backup's recovery point; it is not a missing pre-backup VM.

The cold, restored checkpoint is
`/var/lib/libvirt/images/nr-engine-rehearsal/restore.qcow2` on north32.
QEMU's image check passed. The schema/setup rehearsal uses a new
`restore-upgrade.qcow2` overlay, and libvirt's live XML confirms the intended
backing chain. This is a pre-schema checkpoint for repeating the rehearsal;
it does not establish production rollback or hosted-engine HA recovery.

The connected builder is powered off and never received the backup. Private
restore and setup logs stay under `/root/northrack-engine-rehearsal` in the
quarantined guest. The backup also remains privately staged under north32's
root-only rehearsal state directory. No private backup or logs are committed
to Git. Do not attach either restored disk to a connected lab network.

`lab/restore_engine_backup.py` performs the guarded restoration.
`lab/setup_restored_engine.py` checks isolation again and uses only the local
accepted repository with `engine-setup --offline`. It preserves native
internal authentication by disabling the optional Keycloak introduction.
Public repository configurations are retained privately during setup and
restored afterward. Local API TLS, authenticated management, exact old/new
host behavior and a self-hosted HA cutover remain distinct acceptance items.

### PKCS#12 compatibility discovered by the rehearsal

The first application setup attempt stopped during certificate extraction:
OpenSSL reported unsupported `RC2-40-CBC` encryption in the copied PKCS#12
bundles. The backup restored correctly; container encryption prevented
setup from extracting the copied keys and certificates. A credential-suppressed
legacy-provider read succeeded. This matches the [OpenSSL PKCS#12
documentation](https://docs.openssl.org/3.6/man1/openssl-pkcs12/) and an
[earlier oVirt restore report](https://lists.ovirt.org/archives/list/users@ovirt.org/thread/YI647H7YWRHJKDXNP4DJDEHU4ZWKCHY2/).

The failed overlay is retained as `restore-upgrade.qcow2`. A clean second
overlay, `restore-upgrade-attempt2.qcow2`, was created from the unchanged
pre-schema checkpoint. `lab/modernize_engine_p12.py` repackaged all 11 copied
bundles with AES-256-CBC and SHA256 MACs. It verified identical certificate
fingerprints, key public identities, certificate chains and key aliases
before replacing any bundle. Original bundles remain in the guest's private
`original-p12` directory. No production keys, certificates or crypto settings
were changed.

Legacy reading is confined to the conversion command. Plaintext key material
is held in process memory and a seekable memory file descriptor for OpenSSL;
it is not written to a temporary plaintext key file or printed. The resulting
bundles are readable by the default OpenSSL configuration. The second setup
attempt starts from the clean restored database with these converted copies.

Setup then required an explicit PKI renewal choice. Unattended defaults
declined both renewal and skipping renewal, so that attempt stopped during
environment customization. The guarded helper now supplies
`OVESETUP_PKI/renew=bool:True` for the clone and records the CA before setup.
Acceptance requires the CA public key and subject to remain unchanged. Any
CA certificate renewal is recorded separately from those key/identity checks.
Production certificate renewal has not been performed or approved by this
rehearsal.

### Application startup result

With the copied bundles converted and renewal explicitly enabled,
`engine-setup` completed successfully. The Engine service is active on Rocky
9.9 with `ovirt-engine-4.5.6-1.el9`. Its local API returned HTTP 401 over TLS
with certificate verification enabled. The CA certificate bytes, public key
and subject are unchanged. Isolation and all 1,022 retained RPMs passed the
post-setup checks.

The initial readiness check stopped on a Python 3.9 `socket.timeout` during
startup. The checker now handles that transient exception and supports
`--verify-only`, which requires a successful setup completion marker. The
resumed check passed in 13.3 seconds without rerunning database setup. This
timing measures readiness verification, not a production management outage.

This proves restoration and application startup on the candidate EL9 Engine
platform. Exact old-host coexistence, new-host enrollment, hosted-engine HA,
and the production upgrade/rollback sequence still require rehearsal.

Authenticated TLS API verification also passed and reported the exact release
`4.5.6-1.el9`. It returned 19 VMs, 2 templates, 5 instance types, 3 hosts and
7 storage domains. The first three resource types together account for all
26 rows in the shared `vm_static` configuration table. Their API identifiers
match that table exactly. Earlier counts of 26 were shared database records,
not 26 individual virtual machines.

For this test only, the copied native `admin` account received a temporary
password retained in a root-only file in the clone. Production credentials
were not used or changed. `lab/verify_restored_engine.py` requires the live
isolation checks and successful setup/CA verification before this operation.
It verifies TLS and disallows redirects when sending the test credential.

All three existing hosts report the same stack through Engine inventory:
RHEL 8.4 (`34.el8`), VDSM `4.40.80.6`, libvirt `7.0.0-14.1.el8`, and kernel
`4.18.0-305.7.1.el8_4.x86_64`. The upgrade guide describes EL8.6 or later for
4.5 hosts. Therefore generic EL8/EL9 release support is insufficient to
approve coexistence with these exact old hosts. Rehearse their VDSM behavior
and determine any required host update before the production maintenance
procedure is selected. An EL8.10 guest alone would not represent this stack.

## Host compatibility rehearsal

`lab/compatibility_host.py` creates only disposable EL9 fixtures on north32.
They attach exclusively to the quarantine management network and an isolated
MTU-9000 storage bridge. They use the accepted host manifest
`3752793e6745b1ada9cc092831934556f0cfd65338dcf40d2b70ec87270a6edd`
and promoted provisioning source `2bda4e4bfe1fba2a2e5691b4960d4282c7fd731f`.
Fixture setup supplies blank virtual disks, XFS mounts and VLAN 106 before
calling provisioning with formatting disabled; this nested fixture does not
replace the already-proven MAAS installation test.

The quarantine permits a deliberately scoped NTP exception to north32's
`172.31.241.1:123`. A separate `chronyd -x` service provides the hypervisor's
current time, with `CAP_SYS_TIME` removed. The primary chronyd configuration
is unchanged. Other host access and all external forwarding remain blocked.
This lab-only runtime setup must be restored after a hypervisor reboot.

### EL9 enrollment result

`nr-compat-el9a` enrolled successfully in the new disposable cluster
`nr-compat-el9`, compatibility 4.7. Engine advertises `Intel Haswell Family`
at this level; the older `Intel Haswell-noTSX Family` label is not accepted.
The Engine reports the host Up with VDSM `4.50.6.1-1.el9`. The installed
libvirt/QEMU/Gluster versions match the new-host package set. All post-enrollment
checks passed using the explicit `--engine-managed` checker mode.

Engine configures SASL authentication for local libvirt. A bare root `virsh`
command then fails because it supplies no credentials. VDSM's authenticated
libvirt connection succeeds. The managed checker uses that connection;
it does not weaken authentication to reproduce standalone behavior.

### Corrections required by this test

VDSM 4.50.6.1 creates a comment-only LVM devices file when no mounted host VGs
exist. LVM 2.03.33 reports that this lacks its native `PRODUCT_UUID` metadata.
On the fixture, `lvmdevices --update` followed by `lvmdevices --check` and
`vdsm-tool config-lvm-filter -y` succeeded. This updates LVM's local control
file through its standard tool; no disk was formatted and no identifier was
embedded in deployment code. `tools/prepare_enrollment.py` now performs the
operator-controlled pre-enrollment check. It requires a matching provisioning
receipt, rediscovered storage/network configuration, and no defined VMs.
Automatic repair is restricted to a comment-only devices file whose native
diagnostic requests only missing PRODUCT_UUID/HOSTNAME metadata. Existing
device entries or other changes require investigation. It removes any stale
success receipt before checking and writes a new receipt only after native
VDSM configuration and LVM validation succeed.

On a second freshly provisioned fixture, `nr-compat-el9b`, the first run
initialized the missing native metadata and passed. The second run passed
with `changed: false`. Neither run formatted a disk. This is a separately
invoked enrollment step; it has not changed the promoted MAAS provisioning
revision and must not run on a hypervisor already hosting lab or workload VMs.
The second fixture subsequently enrolled Up and passed all managed-host
readiness checks under the same isolated Engine and reviewed OVN correction.

The packaged OVN role checked only whether `ovn_central` was defined. With
no external provider assigned and an empty central address, it still invoked
`vdsm-tool ovn-config`; positional arguments shifted and the host's FQDN was
treated as a tunneling network name. `lab/patch_compat_ovn.py` requires the
exact original packaged-task SHA-256, retains its backup, and strengthens
the two presence guards for missing/null/empty/omitted values. Valid IPv4
and IPv6 settings remain enabled. Four regression tests passed in the
Engine's actual Jinja environment. An earlier [oVirt issue report](https://lists.ovirt.org/archives/list/users@ovirt.org/thread/FSGWGSNKABHU45DNJQPBY4HIHR6QUFSU/)
describes the same absent-provider failure. Only the isolated Engine is
patched; production use requires the final reviewed maintenance procedure.

The original task SHA-256 is
`008e4cc4c0b15f70b1eaf34ceebe3691c6a8cfbb79e5a7beac71ba9db7bc4e86`;
the corrected task is
`407fb918758bcc3ebf0bcefacc0f5d911853a954a554ec69b72ec0a1e0eaaf09`.
Private patch/enrollment receipts are under the cloned Engine's rehearsal
directory. Guest host checks, logs and readiness receipts remain on the
fixture. `lab/enroll_compat_host.py` can only add the named isolated fixtures,
disables fencing and hosted-engine deployment, and requires an explicit
`--reinstall` for a failed fixture. The cluster-scoped deployment hook retains
the storage-only Gluster firewall boundary.

### Older-host media preparation

Archived oVirt Node 4.4.8 media from September 3, 2021 is retained for read-only
package inspection. The publisher's signed MD5 checksum was authenticated
using its documented legacy key fingerprint
`31A5D7837FAD7CB286CD3469AB8C4F9DFE590CB7`. The retained ISO SHA-256 is
`d6c3cfb15f5c4836edda501f0a392559cfbac5baea8748e44abd5f91e14cf26e`.
Its installer metadata identifies CentOS 8.4.2105. Read-only payload inspection
found the matching VDSM 4.40.80.6, but libvirt 7.6.0 and kernel 4.18.0-338
differ from production. This image has not been accepted as an exact legacy
representative or enrolled.

A fresh, read-only inventory of north33 confirms Rocky 8.4, VDSM
4.40.80.6-1.el8, libvirt 7.0.0-14.1.el8, QEMU 5.2.0-16.el8 and running kernel
4.18.0-305.7.1.el8_4. `lab/legacy_rocky_builder.py` creates a credential-free
Rocky 8.4 builder using the official archived cloud image, SHA-256
`9f1d55a3b8672b1bb08cc9318c12a75fcf3b9152fd63f021c92fe6272ba97bcb`.
The published checksum was obtained over HTTPS; a detached publisher signature
was not verified for this image. The VM uses only the guarded package-builder
NAT network and has no production Engine identity or credentials.

`lab/resolve_legacy_packages.sh` probes archived repositories for the exact
core versions without installing host workloads. It excludes other VDSM,
libvirt and QEMU source builds during dependency resolution. Downloading is
not acceptance: validate every RPM signature, retain a complete manifest,
install from that retained set, and move a credential-free copy to quarantine
before enrollment. No legacy host has been enrolled; old-host coexistence
and any required supported intermediate host upgrade remain unproven.

The corrected resolver explicitly selects x86_64 roots (the archive also
contains foreign architectures) and includes the archived CentOS oVirt 4.4
repository. That repository supplies the oVirt wrapper packages for the
renamed Open vSwitch 2.11 runtime, matching production's package arrangement.
Earlier failed probes are retained separately, without acceptance receipts.
The completed set contains 722 distinct NEVRAs, all signed and with no
conflicting content for the same NEVRA. The VDSM, libvirt and QEMU source
builds match the production pins. Its accepted manifest SHA-256 is
`1db8a69d27c210b2ce817e767ce901f6f3c127629e147804a865723421d1b35e`.

`lab/verify_legacy_packages.py` copies download-only transaction files into
retained storage before any later DNF transaction. It verifies every RPM
signature, architecture and core source build. `lab/install_legacy_packages.py`
requires the reviewed manifest, checks its retained files before and after
installation, and permits only the credential-free EL8 builder. Workload
services remain masked until the host is copied to quarantine. Package
acceptance alone does not prove installation, a matching running kernel,
enrollment or coexistence with the EL9 fixtures.

The core installation passed with the exact requested VDSM, libvirt, QEMU,
Gluster, Python libvirt and kernel packages. The running kernel still needs
verification after booting the quarantine copy. A separate full-host probe
then added the production versions of `ovirt-host`, hosted-engine setup/HA,
and OVN wrapper packages. The vendor metapackage additionally needs the
archived collectd, Ceph Pacific and OpenStack Victoria repositories; the
initial probe failed without them and is retained as evidence.

With those vendor archives, 1,056 RPM signatures passed. The reviewed
full-host manifest is
`86e3c6738b39baa7003fc722a92ac514ddbb050c3105ae2848a97b3e2d66267a`.
The full installation remains a separate receipt from the core installation.
It passed with all requested core versions and production oVirt host,
hosted-engine setup and HA versions intact. Workload/HA services were masked
and no production credentials were present in the connected builder.
`lab/legacy_compat_host.py` requires that successful full-install receipt,
stops the credential-free builder, cold-copies its disk and boots a new copy
only on the quarantine network. It explicitly selects the production kernel
for this fixture, disables external routing/DNS, and permits Engine root-key
access only from the copied Engine. Host workload/HA services stay masked
until the appropriate isolated deployment stage. It verifies the running
kernel, OS, SELinux, KVM, time and isolation before issuing a host-ready receipt.
The cold copy passed those readiness checks with running kernel
`4.18.0-305.7.1.el8_4.x86_64` and VDSM `4.40.80.6-1.el8`. The copied manifest
also matched its reviewed checksum. The original builder is powered off.

The legacy fixture uses a separate cluster at compatibility level 4.6; EL9
fixtures remain at 4.7. Fresh legacy enrollment is one compatibility test,
not a substitute for testing retention of already-enrolled hosts through an
Engine upgrade. In particular, an installer OS/version-policy rejection alone
would not prove that an existing host cannot continue communicating.

### Legacy enrollment and delayed Gluster readiness

The Rocky 8.4 fixture enrolled Up at cluster compatibility 4.6 with VDSM
4.40.80.6-1.el8, alongside the EL9 cluster at 4.7. Its post-enrollment checks
passed: authenticated libvirt 7.0.0, the production kernel, SELinux enforcing,
KVM, synchronized time, required daemons and no default route. This establishes
native management behavior for the tested old core versions; it does not
certify upstream OS support or disposable workload operation.

A simultaneous snapshot then caught `nr-compat-el9b` Non-operational with
`gluster_command_failed`. The Engine log identified its automatic
`gluster peer probe el9b.rehearsal.test` from el9a. That FQDN resolved to the
management address. The host's dedicated storage VLAN and Gluster daemon were
healthy, but management's public zone intentionally disabled the broad Gluster
service. The first Up result preceded this asynchronous cluster-add failure.
Enrollment receipts now explicitly leave sustained readiness and Gluster
membership pending.

`lab/allow_gluster_control.py` tests a narrow runtime exception: TCP 24007,
matching both the peer's management source /32 and the local management
destination /32. It changes only the two named isolated EL9 fixtures. The
public Gluster service stays disabled; brick/data ports are unchanged. Both
identities are validated before either firewall is modified. These runtime
rules disappear after a guest firewall reload/reboot; reapply the lab helper
before repeating peer acceptance. Production policy has not been changed or
approved by this experiment.

With that exception, one explicit reactivation succeeded. All three fixtures
remained Up for 60 seconds and the two EL9 hosts each reported the other as a
connected peer in cluster state 3. `lab/verify_compat_coexistence.py` requires
both sustained Engine state and the expected peer identities; an initial Up
snapshot alone cannot pass. The management/storage distinction is also
described in this [historical upstream Gluster-network discussion](https://lists.ovirt.org/archives/list/users%40ovirt.org/thread/AQOTM2ACBSIBYJMJDRDPVW6FJYMSLWRV/).
The current candidate's actual command log and connection test establish the
behavior observed here.

`lab/probe_compat_brick_port.py` temporarily bound unused TCP port 55000 on
el9b. The el9a management-address connection was blocked; its storage-VLAN
connection succeeded with source 172.31.242.21. The listener exited, wrote no
storage files and displaced no existing process. The installed Gluster service
allows ports 49152-60999 within the storage zone, covering the configured
55000 brick base. This verifies the tested network boundary without claiming
VM disk or Gluster volume acceptance. The generic host check now labels its
public-service check precisely as `public_gluster_service_disabled`.

The production cluster procedure must explicitly select and review the
peer-control policy, deriving any peer allowlist from actual inventory and
resolved addresses. It must preserve MAAS's network configuration and the
storage-only brick/data boundary. This belongs to operator-controlled cluster
setup, not host-specific preseeds. Disposable storage/VM tests, Engine HA and
rollback still precede production cutover approval.

Five regression cases cover missing, disconnected, incomplete, wrong and
additional peer membership. The local suite discovers 89 tests: 85 pass and
four Jinja-dependent OVN guard tests are skipped locally. Those four guard
tests previously passed in the actual Engine environment. The strengthened
coexistence verifier also passed its live 60-second check after the explicit
reactivation, and the affected EL9 fixture passed all managed-host checks again.
Sanitized receipts are retained in the local Sync evidence directory; both
connected package builders are powered off. The restored Engine and three
compatibility fixtures remain on quarantine-only networks.

## Disposable workload rehearsal

`lab/compatibility_host.py` now also creates `el9c` (172.31.241.23). It passed
the same promoted provisioning source, accepted host manifest and native LVM
enrollment preparation as el9b. `lab/prepare_compat_datacenter.py` moved only
the empty EL9 registrations, through maintenance, into a new data center and
cluster named `nr-compat-workload` at level 4.7. The legacy fixture remains in
its original level-4.6 cluster/data center. This prevents the legacy fixture
from being assigned the new disposable storage; it does not test Gluster 8
client access to Gluster 11 volumes.

Gluster management was enabled at the explicit pool stage after all three
EL9 hosts enrolled. The peer-only TCP 24007 experiment was extended to the
three management addresses. Every host then registered every other storage
address. The first volume-create attempt demonstrated that registration from
only el9a is insufficient: the other nodes could not recognize el9a's storage
address. No volume was created. Its empty `.glusterfs` and volume-id metadata
on el9a were preserved by renaming only the verified disposable directory to
`/storage/ssd1/brick/nr-compat-vm.failed-create1`. The script refuses arbitrary
existing contents and does not automate deletion of failed brick metadata.

`lab/compat_storage.py` validates all storage aliases and connected peers,
rediscovers the mounted devices, and creates `nr-compat-vm` with three full
replicas at the 172.31.242.21/22/23 SSD brick paths. It uses the packaged
`virt` option group, automatic client quorum and VDSM ownership. It does not
format devices or use a force flag. The Gluster storage domain became Active
only in the new workload data center. Default Gluster services remain disabled
on management; the narrow control exceptions do not open brick/data ports.

`lab/compat_workload.py` uses the already-pinned official Rocky 9.9 cloud
image, with its SHA-256 reverified after transfer into quarantine. Imageio
upload verifies TLS against the copied Engine CA and reads the qcow2 image
through the installed imageio/NBD client. The workload has one sparse 10 GiB
disk, 2 GiB RAM, two vCPUs and static address 172.31.241.50 without a gateway.
Its ephemeral SSH key stays inside the clone under `/root/.ssh/`.

The independently calculated 4 MiB data witness is
`2b07811057df887086f06a67edc6ebf911de8b6741156e7a2eb1416a4b8b1b2e`.
The guest fsyncs both file and parent directory before returning the first
acknowledgment. Subsequent checks read and hash the existing file.

| Test | Placement | Boot identity | Data result |
| --- | --- | --- | --- |
| Initial boot and fsynced write | el9a | Baseline recorded | Match |
| Live migration | el9b | Unchanged | Match |
| Live migration | el9c | Unchanged | Match |
| Guest OS reboot | el9c | Changed | Match |
| Graceful shutdown and new start | el9a | Changed again | Match |

Authenticated libvirt XML records machine `pc-q35-rhel8.6.0` and a qcow2 disk
using the mounted Gluster filesystem. Its actual driver settings are
`cache=none`, `error_policy=stop`, and `io=threads`, matching the previously
recorded production disk settings. No guest or storage-network faults were
injected during this phase.

The runner initially stopped after upload when key generation in its private
state directory returned Permission denied. Generating the workload-only key
in the standard SSH directory with native labels succeeded; SELinux remained
enforcing and no second disk/upload was needed. A diagnostic then
lost a weak reference to its temporary libvirt connection. Keeping the
authenticated connection alive fixed XML capture. An explicit continuation
used the same VM and previously recorded data witness. Historical failed
units and completed observations are retained; partial operations never
produced a lifecycle acceptance receipt.

`lab/compat_postcheck.py` passed after the lifecycle test. All four fixtures
were Up, the domain remained Active and was absent from the legacy data
center, all nine expected heal clients were connected, and each replica
reported zero backlog and split-brain entries. It reuses the monitoring
parser without enabling a timer or forwarding from quarantine. The extended
coexistence verifier also passed a 60-second check with two expected peers on
each EL9 host. The local regression suite discovers 94 tests: 90 pass, with
the four previously Engine-validated Jinja guards skipped locally.

The workload remains Up on el9a with its witness file. Both public package
builders remain powered off. Sanitized receipts are copied to the local Sync
evidence directory. This is a software/normal-operation rehearsal on nested
VMs sharing one physical host; it does not establish independent hardware
redundancy or replace Engine HA and rollback testing. Finish that rehearsal,
retain its recovery material and package set off-host, then archive/remove
only the named lab domains before physical north32 enrollment. The generic
enrollment preflight deliberately refuses hosts with defined VMs.

## Recovery material and hosted-engine preparation, 2026-12-05

The candidate Engine has a fresh native scope-all backup, verified by
`engine-backup --mode=verify`. `lab/prepare_ha_recovery.py` also records the
current inventory identities, CA hash and running workload witness. These
files are private recovery material, outside this repository. The original
production 4.4 backup remains unchanged.

The following files are retained under the operator's local Sync directory,
`artifacts/engine-upgrade/20261205/`, with directory mode 0700 and file mode
0600. `offhost-verified.json` records matching source and destination hashes.

| File | SHA-256 |
| --- | --- |
| `candidate-456.backup` | `8adbd42a288417562a15d5396751412ae5a431e3fbfa435fc97798647e8baaff` |
| `engine-456-rpms.tar.gz` | `c4e5fe6118c53f12c001e8754c7bb81e4074a529daac8ecef1cd814842c94162` |

The archive contains the 1,022 accepted Engine RPMs, public signing keys and
reviewed manifest, whose SHA-256 remains
`48c391a6126c9ac5bd1dd56a6f81759f741d7ee8d3ef8517d323d4acbbd9e893`.
Only files explicitly named by that manifest are included. Neither Engine
credentials nor backup contents are included in the package archive. The
Engine backup includes configuration and databases; workload disk contents
remain on the disposable Gluster volume and need their own protection.

### Standalone candidate cold-copy recovery

`lab/cold_engine_recovery.py` passed in 369.9 seconds on the isolated north32
hypervisor. It required the verified off-host recovery records before
gracefully stopping only `nr-engine-restore`. It flattened the known overlay
into a new standalone qcow2, checked the image, then booted that copy with
the same domain identity and quarantine-only NIC. The original overlay and
private domain XML are retained. Only one copy was active at a time.

The recovered API matched every recorded inventory ID and the CA hash;
all four old/new fixtures returned Up. The workload had the same boot ID,
4 MiB size and expected data hash before shutdown, while the Engine was off,
after copying, and after API recovery. These are discrete observation
points, not a continuous-write fault test. The candidate now runs from
`candidate-recovery-20261205.qcow2`; the helper deliberately refuses an
automatic rerun over that changed state.

The post-recovery integration check also passed: all managed-host checks,
the Active storage domain, nine connected heal clients, and zero backlog or
split-brain entries. Private receipts `cold-recovery.json` and
`post-recovery-health.json` are retained in the same local Sync directory.
This exercise establishes standalone candidate recovery and management-outage
behavior. It does not establish hosted-engine failover, a native backup
restore into a fresh HA appliance, or recovery to production Engine 4.4.

Five safety regressions confirm the runner refuses to stop the Engine when
off-host retention is unverified, its disk or NIC identity is unexpected,
quarantine forwarding guards are absent, or a partial recovery copy already
exists. The local suite discovers 99 tests: 95 pass and the four previously
Engine-validated Jinja guards remain skipped locally.

### Native hosted-engine rehearsal prerequisites

Inspection of the installed EL9 packages found hosted-engine setup 2.7.2,
HA 2.5.2 and oVirt Ansible collection 3.2.2. The installed role accepts a
custom qcow2 appliance and a backup restore. Use the retained 4.5.6 build;
substituting the latest appliance would change the release under test.
The credential-free package builder is powered off and has never received
the production backup or CA identity. Any appliance preparation must modify
a new copy of its disk, preserving that source.

Before starting the native HA deployment:

1. Prepare and verify a custom 4.5.6 appliance and a local-only accepted RPM
   source. Preserve native internal authentication explicitly; the installed
   role's Keycloak default must not silently change authentication.
2. Provide disposable HA storage with enough capacity for the appliance's
   virtual disk. The current HDD fixtures are only 20 GiB; the installed
   role defaults to a 61 GiB disk, while this builder's disk is 100 GiB.
   Inspect and size the lab devices before creating a separate HA volume.
   This is not permission to resize or format production storage.
3. Use a uniquely identified, empty deployment fixture. Native backup
   restore removes a matching deployment-host registration and the old
   hosted-engine VM from the restored database. Do not accidentally remove
   the host currently running the workload witness.
4. Validate isolation of both the temporary deployment network and the final
   Engine network. The installed role creates a temporary local NAT network;
   the current quarantine checks alone do not validate that new path. Keep
   production-derived identity and credentials away from routed networks.
5. Stop the standalone candidate before starting another restored Engine.
   Keep one active Engine identity. Retain its original disk and the private
   recovery XML for explicit recovery if deployment fails.
6. Restore the fresh candidate backup, verify CA and inventory, deploy HA
   agents on additional fixtures, then exercise Engine restart/failover with
   the workload witness and storage health checks. Retain all receipts.

The installed pre-setup hook runs before backup restoration. It cannot be
used to modernize the old PKCS#12 files after restore. The fresh candidate
backup already contains the converted bundles. Native hosted-engine HA and
recovery to an actual running 4.4 Engine remain distinct acceptance gates.
The pre-setup checkpoint is a 4.5.6 OS with restored 4.4 data, not a bootable
4.4 rollback image. A cold standalone disk exercise must not be presented
as hosted-engine failover or a supported production downgrade.

### Native HA lab preparation

The rehearsal uses a fresh deployment fixture, `nr-compat-el9d`, and keeps
the existing workload and the original three Gluster brick hosts in place.
The HA role targets the existing level-4.7 `nr-compat-workload` cluster.
The custom appliance uses an 8 GiB Engine VM and a 105 GiB virtual disk.
The role uses the lab's existing Engine name and final quarantine address.
Its configured gateway is the quarantine bridge, whose forwarding guard
blocks connections outside that network. The temporary nested NAT also
has an allowlist for the four existing test hosts.

`lab/build_ha_appliance.sh` copied the powered-off package builder and used
`lab/clean_ha_appliance.sh` to validate its unconfigured state, retained RPM
set, and local repository. It reset the copied OS's cloud-init, network,
and SSH identity. The standalone 100 GiB qcow2 passed its image checks.
The artifact SHA-256 is
`d488be1ee8ed58337437c4901aecc51e4424bb2199c51a257dfccb982618d29e`.
The artifact passed the transfer checksum on el9d. The fresh host passed the
promoted provisioning workflow using VDSM `4.50.6.1-1.el9`.

`lab/prepare_ha_storage.py` verified the three HDD image paths, guest disk
serials and XFS mount identities before their online resize to 128 GiB.
All three filesystems retained their UUIDs. The new `nr-compat-ha` Gluster
volume is started with three HDD bricks and automatic client quorum.
El9d mounted it read-only through the storage VLAN in a private mount
namespace and reported 126 GiB available.
The workload remains on its original SSD volume.
After the storage change, the workload returned its original boot ID and
the expected hash of its 4 MiB witness. The volume and fixture receipts are
retained in the operator's Sync evidence directory.

`lab/stage_native_ha_rehearsal.py` waits for the deployment fixture and
appliance receipts, then transfers the appliance and starts the installed
hosted-engine Ansible role. Stage the reviewed `tools/prepare_enrollment.py`
in `/opt/northrack-compat/tools` on the fresh fixture before its bootstrap
service starts. `lab/check_ha_bootstrap.py` checks the actual temporary VM's
NIC, DHCP lease, RPM version, and blocked routes at the native pre-restore
pause. `lab/release_ha_restore.py` then stages and rechecks the backup, uses
the same checksum-guarded lab OVN correction, and confirms the standalone
Engine is off and the workload witness still matches before releasing the
pause. Inspect the native installer and HA state before any retry.

The installed prefix check requires a gateway route before it creates the
nested bridge. A main-table route for the subnet caused libvirt to report
an overlap. The rehearsal uses a policy route only for `192.168.222.1`
through the quarantine bridge. Native network activation passed with this
rule, and the kernel selects the local bridge address once it exists.
The release helper removes the temporary policy route before backup restore.

The installer initially ran as `initrc_t` and `virsh net-define` failed to
open its generated network file. Relabeling that file alone did not fix the
failure. The same command passed with the disposable fixture's authorized
interactive sudo context, `unconfined_t`, while SELinux stayed enforcing.
The native installer unit now explicitly matches that context. The MAAS
first-boot provisioning service retains its separately tested context.

The first bootstrap guest booted with no `/etc/machine-id`. D-Bus and
NetworkManager failed, and the temporary DHCP listener received no requests.
Initializing a unique machine ID from the fixture VM UUID restored D-Bus and
NetworkManager, and the guest then obtained a DHCP lease. The image-cleaning
helper now leaves an empty machine-ID mount target for systemd to initialize
on first boot.

The first installer run remained in its SSH wait after the guest was
rebooted, even though new root SSH and Ansible ping sessions succeeded.
The retry preserves the first trial disk and log, starts from a new copy
with the machine-ID fix, and explicitly selects `/usr/bin/python3`. The
standalone Engine remains available until the temporary guest passes the
isolation check and the restore is released.

The repaired appliance obtained DHCP on its first boot and passed the
installer's delegated SSH readiness check. The next task stopped when it
tried to append to `/root/ovirt-engine-answers`, a file normally supplied
by the appliance. A direct read confirmed the file was absent. The custom
image now seeds a private answer file with the standard environment section.
The native role supplies the restore-specific settings and credentials.

The answer-seeded trial passed the native pre-restore pause. Its temporary
guest acquired `192.168.222.233` using the expected test MAC and could not
connect to the production Engine, MAAS, production storage, or the public
HTTPS test endpoint. The guest had the pinned 4.5.6 Engine and no existing
Engine configuration. The release helper reverified the backup hash on el9d,
stopped the standalone candidate, and confirmed the running workload's boot
ID and data hash before releasing the restore.

Native backup restore and offline `engine-setup` then passed. The restored
CA hash matched the previous candidate exactly. An authenticated API call
from the temporary guest reported all four old and new compatibility hosts
Up and the disposable workload Up. A direct workload check during the
management outage matched the original boot ID and 4 MiB hash. The native
role waits 600 seconds after restored Engine startup before proceeding with
host and storage configuration. This checkpoint proves backup restore and
Engine setup. Hosted-engine storage activation and agent failover require
their own acceptance results.

The first host enrollment failed before an el9d registration appeared.
The async Ansible result recorded HTTP 500. The Engine log recorded token
session termination 41 ms before the request failed in
`GetClusterByNameQuery`. The role starts the host module in the background
and revokes its token immediately afterward. This ordering is the likely
cause of the failure. The fixture never started an HA agent.

The failed temporary guest was shut down and the standalone candidate
restarted from its preserved recovery disk. The workload's original boot
ID and data hash still matched. `lab/fix_native_ha_host_add.py` backs up the
packaged role task and checks its original hash before changing the lab
role. The host module now submits the request before Ansible revokes the
token. VDSM enrollment still runs asynchronously in Engine, and the existing
status task waits for it. The modified task SHA-256 is
`a16f6e4e777c50183d3eb05fba6b48876cb4e1c78cd13f898be0173a5a847c79`.
The isolated retry uses the same verified appliance and backup, with a new
temporary guest isolation check before the backup is released.

On December 6, authentication to the standalone lab Engine failed because
the rehearsal administrator password had expired. The follow-on attempts
temporarily locked the account. The native JDBC admin tool extended the
validity and unlocked the disposable account without changing its password.
Authenticated API access then returned all four fixtures Up. The retry also
has a local post-setup hook that applies those two account operations only
after checking the temporary guest's hostname, MAC, and isolated subnet.

The synchronous host-add task reached the Engine's SSH validation and
returned HTTP 409 for el9d. The fixture's SSH log recorded that its root login
policy refused the temporary Engine address. The disposable fixture now
allows root public-key authentication only from `192.168.222.233` and
`172.31.241.10`; the effective configuration still denies root on other
sources. A direct connection using the restored Engine's own private key
and el9d's pinned host key returned UID 0. The next native trial includes
both the token-order correction and this fixture access correction.

With both corrections present, oVirt added el9d and started its VDSM
installation. The bundled Ansible service inventory then parsed a
continuation line in a retired failed transient unit's multiline description
as a service record. The parser raised `IndexError`. Resetting only those
retired failed units removed the line while retaining their journal history.
A targeted reinstall of the same el9d record completed VDSM deployment.

Engine then marked el9d non-operational because its automatic Gluster peer
probe from el9c could not add `el9d.rehearsal.test`. The three existing hosts
had the scoped management firewall rules but lacked that name mapping. Each
now resolves the name to `172.31.241.24` and passed a TCP 24007 connection.
The native role had already entered cleanup, so the next run starts from
the retained appliance and rechecks isolation before restoring. Successful
Gluster peer membership, shared Engine storage and HA failover are pending.

### Native HA acceptance, December 6

The replay with corrected peer resolution enrolled el9d, created the
`nr-compat-ha` Gluster domain, copied the Engine disk and initialized the HA
lockspace. The agent booted the Engine at the final quarantine address.
HTTPS validated against the retained CA. The role rewrote `/etc/hosts` with
mode 0600, which denied name resolution to the Engine process. Restoring
mode 0644 and the five fixture records recovered all management connections.

The installer itself had already stopped while waiting for its external
bootstrap VM to be marked Down. After management recovered, that exact
external record was Down, had no host or disks, and matched the absent
temporary libvirt VM. It was removed with the detach-only API option. The
shared Engine, broker and agent remained active. Native setup's recorded
exit is retained with the corrective actions.

El9b was enrolled as an additional hosted-engine host with explicit
public-key authentication. `lab/native_ha_acceptance.py` requests the full
host representation to verify HA fields and limits candidate enrollment to
the idle el9b fixture. Both agents reported a live score of 3400 before the
test. The Engine ran on el9d and the workload on el9a.

`lab/exercise_native_ha_failover.py` gracefully shut down only the nested
el9d host. El9b automatically booted the Engine from Gluster. The runner
verified HA health and CA-validated HTTPS 200 while el9d was still off,
281.8 seconds after issuing the shutdown. The workload stayed on its
original boot ID and 4 MiB data hash at all three observation points. El9d
was then restarted. The receipt is `native-ha-failover.json` in the local
Sync recovery evidence directory.

Postcheck confirmed all five fixtures Up, with el9b still running the
Engine and el9d publishing current standby metadata. The HA domain was
Active. Both Gluster volumes reported connected heal clients, zero backlog
and zero split-brain on all three brick hosts. The authenticated inventory
receipt is `native-ha-postcheck.json` alongside the failover receipt.

This test covers restart on a second nested HA host after a graceful source
shutdown. Independent physical fault domains remain a separate acceptance gate.

## Rollback to Engine 4.4.8.6

The rollback guest on north32 uses its own libvirt network, `nr-engine-rollback44`.
There is no forwarding, DNS, DHCP, default route, or physical uplink. The
hypervisor blocks forwarded traffic and guest-initiated connections to the host.
Before transferring the production backup, the runner verified the guest's
single NIC and confirmed that production and other lab endpoints were unreachable.

The signed oVirt appliance from August 26, 2021 supplied the CentOS Stream 8
base. It shipped with Engine 4.4.8.5. The offline transaction upgraded all 18
installed Engine core packages to `4.4.8.6-1.el8`, including the matching
`python3-ovirt-engine-lib` package. PostgreSQL and Data Warehouse match production.
The appliance uses `centos-stream-release-8.5-3.el8` and kernel
`4.18.0-331.el8.x86_64`. Production uses `centos-stream-release-8.6-1.el8` and
kernel `4.18.0-338.el8.x86_64`.

Verify the archive signature on EL8 with the pinned oVirt publisher key before
using `lab/extract_rollback44_appliance.py`. Keep the signed RPMs, checksum
manifest, and verified disk in the private north32 rehearsal directory. Use
`lab/rollback44_guest.py` to boot a fresh copy with the Engine masked. Ensure
the mask has a valid SELinux context before checking the installed build with
`lab/rollback44_restore.py install`. Only then stage the verified original
backup and run `restore`. Use `verify-reboot` after confirming a full VM
shutdown and start through libvirt. Keep the guest and its original production
identity on the isolated network throughout.

On December 6, 2026, the original production backup passed native verification
and restored on Engine 4.4.8.6. The first API request timed out during startup.
An explicit verification retry passed against the existing restore. After a
complete ACPI shutdown, a cold start reached authenticated API verification in
66 seconds, or 78 seconds from the shutdown request. The boot ID changed. Both
checks validated HTTPS against the unchanged production CA and matched the API
resource IDs against the restored database. The inventory included 19 VMs,
2 templates, 5 instance types, 3 hosts, and 7 storage domains.

The powered-off guest is retained on north32. `installed.json`,
`pre-reboot.json`, `post-reboot.json`, `cold-boot.log`, and `SHA256SUMS` are in
`artifacts/engine-upgrade/20261206/rollback44` in the local Sync workspace.
This proves that the existing release can boot and serve the original backup
after reconstruction. Production rollback still requires a reviewed procedure
for the hosted Engine, existing Gluster storage, and the management handoff.

## Production gate

**Decision pending.** The December 6 read-only check found Engine 4.4.8.6 and
Apache active at `ovirt-mgr.ecboces.org` (`10.11.0.150`). The Engine VM is
healthy on north33. North34 and north36 report current standby records. All
three run VDSM `4.40.80.6-1.el8` and hosted-engine HA `2.4.8-1.el8`. The
original hosted storage uses the Gluster `engine` volume on north33, north34,
and north36, with north36 as arbiter. Both peers reported connected from
north33. The shared HA metadata also retains an old north35 entry with score
zero and stale status. North35 is absent from the current Gluster peer list
and brick inventory. Account for the stale entry before reusing that host.

### Choose the production upgrade and return path

Keep 4.5.6 on EL9 as the candidate. The lab restored the 4.4.8.6 backup into
4.5.6 on EL9, tested EL8 and EL9 host coexistence, and tested native hosted
Engine on separate Gluster storage using a 4.5.6 backup. The upstream
self-hosted upgrade guide starts by updating 4.4 to its latest maintenance
release. Select the documented upgrade sequence or explicitly accept the
rehearsed backup/restore approach after validating the full hosted-Engine
handoff. See the [oVirt self-hosted upgrade guide](https://www.ovirt.org/documentation/upgrade_guide/).

Before scheduling the change, rehearse the selected sequence end to end with
independent old and replacement hosted-Engine storage and one active Engine
identity. Record the target host, storage domain, IP and DNS handling, exact
commands, and how to return active management to the original hosted VM.
Prove that the original HA agents, storage lease and VM can resume after the
replacement is stopped and prevented from restarting. Establish a separate
rollback procedure for any stage that changes the original HA host
configuration or shared storage metadata. Preserve the original Engine VM,
Gluster volume, and HA configuration through the rollback decision.

### Define the production maintenance boundary

1. Reserve up to **24 hours**, including rollback, for a management-only
   outage. Existing workloads are expected to keep running. The outage clock
   starts when Engine management is taken offline and ends when the restored
   management service passes the acceptance checks. Set the rollback decision
   deadline by subtracting the rehearsed rollback duration, verification time,
   and a contingency allowance from the end of the approved window. The lab
   measured 281.8 seconds for candidate HA failover and 78 seconds for the old
   standalone guest's shutdown through verified cold start. Measure the full
   cutover and return before setting the decision deadline or choosing a date.
2. Verify direct access to the original hosts and out-of-band consoles. Record
   authenticated inventory, running workload health, current CA, hosted-Engine
   placement and standby scores, storage-domain status, and a fresh heal
   summary. Pause administrative changes. Take a fresh consistent scope-all
   backup at the management freeze, verify it, and confirm an off-host copy.
3. In the approved window, place the original hosted Engine in global
   maintenance, shut it down cleanly, and verify it is down before granting
   its management identity to the replacement. Plan for interruption of the
   portal, API, scheduling, and Engine-driven recovery. Keep workload and
   storage checks independent of the Engine.
4. Require authenticated portal and API access, expected CA and inventory,
   healthy management of all three old hosts, active original storage
   domains, and working replacement HA before accepting the cutover. Start
   rollback for a failed check that cannot be recovered within the window,
   or when the remaining window reaches the measured rollback reserve.
5. To roll back before changes to the original HA configuration, shut down
   the replacement and verify it cannot reclaim the identity or restart.
   Return management addressing to the original hosted Engine and bring up
   the original VM and HA using the rehearsed steps. Verify authenticated
   management, host, storage, workload and standby health before reopening
   administrative changes. Preserve both backups and logs.

Keep the existing compatibility levels, workload placements, and production
storage layout fixed through this window. New-host enrollment, Gluster pool
creation, and workload migration have their own acceptance steps.

### Record the handoff rehearsal timings

| Checkpoint | Evidence to capture |
| --- | --- |
| Original Engine healthy | Authenticated baseline, hosted placement and standby state, and a running guest with an independent data witness. |
| Management freeze | Timestamp when the original Engine goes offline, verified backup location, and proof the original VM and its HA agents cannot reclaim the management identity. |
| Replacement acceptance | Timestamp when the replacement passes the management checks, with the original Engine still stopped and the workload witness intact. |
| Rollback decision | Timestamp when the operator starts the return, then proof the replacement is stopped and cannot restart under the shared identity. |
| Original Engine accepted again | Timestamp when the original Engine passes the management checks, the original hosted HA state is healthy, and the running workload still matches its data witness. |

Use the elapsed time from the rollback decision through original-Engine
acceptance to set the rollback reserve. Stop and investigate any workload
interruption or overlapping management identities before proceeding.

#### Prepared-image timing on north32

`lab/time_engine_handoff.py` uses the previously restored, standalone
4.4.8.6 VM and the existing two-agent 4.5.6 hosted Engine on lab Gluster.
It verifies global maintenance and the absence of the hosted VM in libvirt
on both HA hosts before starting 4.4.8.6. It confirms the standalone VM is
fully powered off before releasing global maintenance to start 4.5.6. Each
direction ends at authenticated API and workload acceptance. The 4.5.6 check
also requires all five fixtures up, a healthy HA agent, a live standby agent,
and the HA storage domain active. The workload check samples the same boot
ID and persisted-file checksum from outside either Engine.

| Direction | Previous Engine confirmed off | Acceptance complete |
| --- | ---: | ---: |
| 4.4.8.6 to hosted 4.5.6 | 8.2 seconds | 186.3 seconds |
| Hosted 4.5.6 back to 4.4.8.6 | 16.6 seconds | 86.9 seconds |

Times start at the shutdown request for 4.4.8.6 and at the start of global
maintenance for the 4.5.6 return. Both directions passed. All seven workload
observations matched. The isolated 4.4.8.6 guest is powered off again, and
the 4.5.6 lab baseline passed after restoration. The receipt is
`artifacts/engine-upgrade/20261206/handoff/handoff.json` in the local Sync
workspace.

These are timings for prepared Engine images on separate quarantine networks.
The production rehearsal still needs a fresh backup and replacement deploy,
the management address handoff, and reactivation of the original hosted
Engine and its Gluster lease. Use that full-path measurement for the
production rollback deadline.

#### Full hosted-Engine timing fixture

The full timing topology uses three isolated EL8 guests and one EL9
deployment fixture on north32. Both Engine guests use the same lab-only
management address, `172.31.243.10`. Their disk storage and HA leases are
separate. The old Gluster volume, `nr-fullha-old`, uses two data bricks and
one arbiter in the EL8 fixtures. The replacement volume, `nr-fullha-new`,
uses three new virtual disks on the existing isolated EL9 Gluster pool.
Both volumes passed their creation checks. The 4.5.6 appliance and the
replacement host's retained VDSM `4.50.6.1-1.el9` passed verification.

The packaged 4.4 installer requires a gzip-compressed OVA. Its verified
appliance was upgraded offline from 4.4.8.5 to 4.4.8.6 using the retained
18 signed Engine RPMs and then repackaged. The first legacy installer run
tried a public mirror on the quarantined host. Pin the EL8 fixtures to
their retained signed RPM repository before starting the native role. The
temporary Engine also needs its own retained RPM repository because the
packaged Engine setup role performs a package-presence transaction before
offline setup. The bootstrap isolation checks gate release to Engine setup.

The native role reached finalization after creating the old HA storage
domain, target VM and configuration volumes. It stopped when VDSM could
read the configuration directory but lacked read permission on the tar
file generated by root. `lab/resume_old_hosted_finalization.sh` verifies the
newly allocated target volumes, corrects access to that single archive and
continues with the original VM and storage IDs. Keep the original upload and
bootstrap logs private. The replacement fixture mounted its separate
Gluster volume read-only over `storage106` and reported 126 GiB free.

The resumed original Engine booted from `nr-fullha-old`. On December 7 the
old guest agent reported the verified final management address and its HA
agent reported a healthy Engine. SSH through the original HA host retained
the pinned bootstrap host key. The CA-validated, authenticated API reported
`4.4.8.6-1.el8` and the expected hosted VM, Gluster domain and management host.
The fresh scope-all backup was taken from that isolated hosted Engine after
stopping its management service. The backup passed native verification and
its retained copy matched the source SHA-256.

The replacement restored that fresh 4.4 backup, converted the restored
PKCS#12 bundles before setup, and booted 4.5.6 from its separate Gluster
domain at the shared address. The measured sequence included the native
stabilization wait, retries for host enrollment, and the shared disk copy.
The EL9 host required a libvirt TLS socket ordering correction, the existing
OVN presence fix, and native initialization of its empty LVM devices file.
The final image needed `/etc/hosts` mode 0644 and the two lab host names
restored before authenticated management reconnected.

**Automatic return failed.** Both original OVF_STORE files were rewritten
during replacement management and contained only `info.json` and
`metadata.json`. The old HA agent still held its original storage lockspace.
Its fallback `vm.conf` lacked XML, and the old VDSM rejected `VM.create`
with `KeyError: 'xml'`. Keeping the original hosted storage available to
the replacement therefore leaves a rollback dependency beyond the database
backup and powered-off original disk.

With the replacement powered off in global maintenance, the original VM was
launched through `hosted-engine --vm-start --vm-conf=<file>` using the exact
XML from its first successful lab VDSM launch. The recovery helper verifies
the original VM UUID, Gluster domain, disk, MAC, and lockspace before use.
This is an assisted recovery path. Use the independently saved, validated
original VM definition for the fallback in the production runbook.

| Full rehearsal checkpoint | Result |
| --- | --- |
| Forward to accepted 4.5.6 | 76 min 12 sec to 77 min 16 sec. The observer was restarted with a longer deadline while the installer continued. The backup-copy timestamp and last verified original baseline bound the forward time. |
| Automatic return | Failed on the missing OVF and the fallback `vm.conf`. |
| Assisted return to 4.4.8.6 | 9 min 33 sec from the rollback decision through validated API and original HA lease readiness, including diagnosis and the manual VM launch. |

The replacement API reported both the EL8 and EL9 fixtures Up at the shared
address. The recovered original returned under the same VM UUID and Gluster
domain ID and again reported its original EL8 host Up. The replacement was
powered off in global maintenance. The independent workload in the existing
quarantine lab retained its boot ID and persisted-file checksum at the
sampled checkpoints. This test used an isolated reconstruction with one
original HA agent. Production maintenance approval still requires review
of the exact cutover and assisted return on the production HA topology.

The reviewed outcome and raw receipts are in
`artifacts/engine-upgrade/20261207/full-handoff` in the local Sync workspace.

The management outage starts at the original Engine service stop. Capture
the time to create, verify and retain the fresh backup, power off the old
Engine, deploy the replacement, and verify it at the shared address. For
the return, first put the replacement agents in global maintenance and
verify the replacement is powered off. Release only the old HA environment
and verify original VM identity, Gluster storage lease, authenticated API,
host state and the independent workload witness. Record preparation time
outside the outage separately. Keep the 24-hour maximum open until these
checks produce a full timing receipt.

### Saved production VM definition

On December 7 the running 4.4.8.6 Engine was healthy on north33. A read-only
capture preserved its native hosted-Engine `vm.conf`, the embedded recovery
XML, and the running libvirt XML in
`artifacts/engine-upgrade/20261207/production-original-vm` in the private
Sync workspace. The installed hosted-Engine parser accepted the recovery
file. The decoded XML matched the running VM UUID, NICs, Gluster domain,
disk image and volume IDs. North34 parsed the saved bytes. North36's locally
generated file differed byte for byte and matched the saved VM, NIC and disk
identities. All saved files passed post-transfer SHA-256 verification.

The completed lab return and the validated production capture support
reserving a management maintenance date. Before starting, approve the exact
4.5.6 path, replacement host and storage, rollback decision time, and
operator access. Refresh and verify the definition if the VM or storage
configuration changes. Take and verify the fresh Engine backup at the
management freeze.

For the known missing-OVF failure, use the saved `vm.conf` with
`hosted-engine --vm-start --vm-conf=<file>` on an approved original HA host.
First verify the replacement is powered off and prevented from restarting,
the original VM is off, and the original Gluster lease is available. Then
verify the original API and host and storage state before restoring normal
HA and reopening management. Review and stage this fallback at the start
of the window. The lab already exercised the launch and verified recovery.
See the [oVirt hosted-Engine recovery command](https://www.ovirt.org/media/Hosted-Engine-4.3-deep-dive.pdf#page=58).

## Sources

- [oVirt upgrade guide](https://www.ovirt.org/documentation/upgrade_guide/)
- [oVirt 4.5.6 supported platforms](https://www.ovirt.org/release/4.5.6/)
- [oVirt 4.5.7 release packages](https://www.ovirt.org/release/4.5.7/)
- [Upstream 4.4-to-4.5 backup/restore support](https://bugzilla.redhat.com/show_bug.cgi?id=2072881)
- [oVirt 4.4 Engine RPM archive](https://resources.ovirt.org/pub/ovirt-4.4/rpm/el8/noarch/)
- [oVirt 4.4 appliance archive](https://resources.ovirt.org/pub/ovirt-4.4/rpm/el8/x86_64/)
- [EL8 archived Engine packages](https://vault.centos.org/8-stream/virt/x86_64/ovirt-45/Packages/o/)
- [EL9 virtualization SIG packages](https://mirror.stream.centos.org/SIGs/9-stream/virt/x86_64/ovirt-45/Packages/o/)
