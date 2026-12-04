# Rocky deployment and new cluster readiness

The approved endpoint is a new north31/32/35 cluster ready to receive workloads
under the existing, upgraded self-hosted Engine. Workload migration is separate.

## Progress

- [x] North32 OS deployment, XFS mount and manual host-role pilot.
- [x] Confirm Engine 4.4.8.6 on CentOS Stream 8; old hosts run EL8.
- [ ] Implement shared MAAS preseed and runtime discovery.
- [ ] Promote code and a retained, verified package release.
- [ ] Redeploy north32 through the shared automatic path.
- [ ] Validate reboot, idempotency, and failure/retry behavior.
- [ ] Inventory and back up Engine, including an off-host recovery copy.
- [ ] Rehearse restore and supported intermediate Engine upgrades in isolation.
- [ ] Review production maintenance window, measured outage and rollback.
- [ ] Perform approved Engine upgrade and verify the existing environment.
- [ ] Deploy north31 and north35 using the accepted shared release.
- [ ] Enroll the new hosts and configure their Gluster storage explicitly.
- [ ] Validate disposable VM storage, migration, restart and Engine HA.
- [ ] Integrate and test TLS syslog health, disconnect/heal and recovery alerts.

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
after three minutes. Receiver address/port, trust chain, mutual TLS requirements
and alert routing are pending operator input. Recovery requires observed
healthy peers, bricks, heal connections and backlog status.
