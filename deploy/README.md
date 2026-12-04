# Shared Rocky deployment

MAAS owns disks, XFS formatting, UUID-backed mounts and networking. Configure
an ext4 root, XFS `/storage/hdd1` and `/storage/ssd1` on separate physical disks,
and one VLAN 106 with a 9000-byte MTU on its parent and VLAN. The bundled Curtin
supports the native MAAS BIOS/GPT layout, including its reserved partitions.

Render `deploy/curtin_userdata_rocky9.template` with
`python3 tools/render_preseed.py --commit FULL_GIT_COMMIT`. Install that output
as `curtin_userdata_custom_amd64_generic_rocky9-9-packer-20261117` on MAAS.
Save existing templates outside the preseed search directory and retire the
hostname-specific overrides after checking the shared rendered configuration.

The template retains named administrator access and enables
`northrack-firstboot.service`. Systemd runs the repository's script as root
after cloud-init and mount setup. Runtime discovery validates distinct data
devices and the configured VLAN without a hostname or machine ID allowlist.
Only the firewall zone is adjusted by the network provisioning role. Data
formatting is disabled, and existing MAAS fstab entries are preserved.

## Promote a release

1. Create a signed package acceptance set using `tools/verify-rocky9-rpms.sh`.
   Archive `manifest.json`, `ACCEPTED`, `keys` and `rpms`, including repodata.
   Check its SHA-256 and retain the original acceptance evidence off-host.
2. Upload the archive as a versioned GitHub release asset. Record its immutable
   URL, archive SHA-256 and approved manifest SHA-256 in `deploy/release.json`.
3. Run the repository tests, validate scripts and the systemd unit, and exercise
   discovery and provisioning on the disposable pilot. Publish the source commit.
4. Render the preseed at that exact commit. Save production rollback copies,
   install the image-scoped template, and verify MAAS's generated Curtin plan.
5. Redeploy the pilot, verify reboot recovery and failure/retry behavior, then
   fast-forward `main` to the accepted source commit and promote the release.
   The installed preseed pins the commit; advancing a branch alone does not
   change future deployments.

The package archive is extracted outside DNF's temporary download paths. The
manifest is checked before provisioning, after the Ansible bootstrap and after
the complete host role. First boot writes `/var/lib/northrack/ready.json` only
after host acceptance. Failures require `systemctl restart northrack-firstboot`.
Read progress with `journalctl -fu northrack-firstboot.service`. Whole-service
automatic retries are disabled. Cluster enrollment remains an operator step.
