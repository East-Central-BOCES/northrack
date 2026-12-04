# Gluster disconnect and self-heal recovery

Use this runbook for the Rocky 9.9 / Gluster 11.1 replica-3 cluster. The
targeted SHD restart was verified in the disposable three-node lab, including
unchanged brick process IDs and verification of acknowledged durable writes.
Repeat its acceptance test on the new physical cluster before production use.

The operator owns alert configuration and escalation outside this project.
This runbook starts when an operator receives an alert or observes a storage
failure. The [recorded test results](round2-results.md) describe the evidence
and its limits. Running VMs and zero reported backlog can coexist with
disconnected heal clients.

## 1. Identify the incident and preserve evidence

Open an incident record with UTC time, affected hosts, volumes, storage domains
and VM symptoms. Obtain the real volume names from the Engine storage-domain
configuration and `gluster volume list`. Confirm volume membership before any
recovery command. Commands below run in a root shell on the identified host.

```bash
sudo -i
gluster volume list
gluster peer status
gluster volume info
```

Select one actual affected volume and save its baseline output. Repeat for
every affected volume and copy the evidence off the host when practical.

```bash
read -r -p 'Affected Gluster volume name: ' volume
gluster volume info "$volume"
umask 077
incident=$(mktemp -d /var/tmp/gluster-recovery.XXXXXX)
date -u > "$incident/time.txt"
hostname -f > "$incident/host.txt"
gluster peer status > "$incident/peers.txt"
gluster volume info "$volume" > "$incident/volume-info.txt"
gluster volume status "$volume" > "$incident/volume-status.txt"
gluster volume heal "$volume" info > "$incident/heal-before.txt" 2>&1
gluster volume heal "$volume" info split-brain > "$incident/split-brain-before.txt" 2>&1
journalctl -u glusterd --since '-30 minutes' > "$incident/glusterd-journal.txt"
tail -n 500 /var/log/glusterfs/glustershd.log > "$incident/shd-log.txt"
findmnt -rn -o TARGET,SOURCE,FSTYPE,UUID > "$incident/mounts.txt"
printf 'Evidence directory %s\n' "$incident"
```

If one query fails, retain its error and investigate the failure. A failed or
incomplete query cannot establish healthy storage.

## 2. Restore basic connectivity and assess workload safety

On each member, verify both data mounts, the storage link, peer state and
brick availability. Identify the storage VLAN using `ip -d link show type vlan`.
Use the known peer storage addresses from `gluster volume info` for reachability
checks. Confirm VLAN, bond members, MTU, routes and the storage firewall zone.

```bash
findmnt --mountpoint /storage/hdd1 -o TARGET,SOURCE,FSTYPE,UUID
findmnt --mountpoint /storage/ssd1 -o TARGET,SOURCE,FSTYPE,UUID
ip -br address
ip -d link show type vlan
firewall-cmd --get-active-zones
systemctl status glusterd --no-pager
gluster peer status
gluster volume status "$volume"
```

- A disconnected peer or offline brick requires network, host or brick-service
  repair first. Restore the affected path and recheck the cluster.
- A missing or unexpected data mount requires filesystem/device investigation.
  Brick startup requires the intended XFS filesystem mounted at its configured
  path. A directory on the OS filesystem is insufficient.
- If quorum is lost, storage reads fail, or VMs are paused, record those symptoms
  and quiesce affected workloads through the Engine when possible. Escalate if
  graceful workload control fails. Restore quorum before attempting normal VM
  operation.
- Split-brain, conflicting contents, XFS errors, missing bricks or unexplained
  topology changes require a separate data-recovery procedure. Stop this SHD
  procedure at that point. Determining the correct replica requires evidence
  about application data and durable writes.

After a single-node fault, complete healing before planned maintenance of
another replica. Recovery of application availability alone does not establish
full replica redundancy.

## 3. Check healing and actual SHD connections

Run these checks from a healthy member for each affected volume.

```bash
gluster volume heal "$volume"
gluster volume heal "$volume" info
gluster volume heal "$volume" info split-brain
gluster volume status "$volume" shd
```

Healing may take time. Record backlog counts at one-minute intervals. A
decreasing backlog indicates progress. Fifteen minutes without progress is
a diagnostic/escalation threshold, rather than permission for a broader restart.

On each host, inspect its SHD PID file. Several volumes may share one PID.
Collect all affected volume names and unique SHD PIDs before taking action.

```bash
find /run/gluster/shd -name '*-shd.pid' -type f -print -exec cat {} \;
gluster --print-statedumpdir
```

For a chosen PID, confirm the process identity before requesting its statedump.
Use the actual dump directory printed by Gluster.

```bash
read -r -p 'SHD PID from the affected volume PID file: ' shd_pid
python3 - "$shd_pid" <<'PY'
from pathlib import Path
import os
import signal
import sys
pid = int(sys.argv[1])
if pid <= 1 or b'--process-name\x00glustershd\x00' not in Path(f'/proc/{pid}/cmdline').read_bytes():
    raise SystemExit('PID is not a verified Gluster self-heal daemon')
os.kill(pid, signal.SIGUSR1)
print('Requested statedump for SHD', pid)
PY
```

In the newly generated dump, inspect `xlator.protocol.client` sections for each
volume's `*-client-*` connections. Use the active graph before `[oldgraph[0]]`.
Every expected brick connection must show `connected=1`. Derive the expected
count from the actual volume topology. The lab's total of 18 connections applies
only to its three hosts and two three-brick volumes.

Save the dump in the incident record. A running SHD with `connected=0` after
network and brick recovery matches the failure reproduced in the lab.

## 4. Recover an identified stale SHD

Proceed after peer and brick connectivity has recovered, data mounts are correct,
split-brain counts are zero, and the expected stale SHD connection pattern is
identified. For two-node outages or uncertain replica state, first quiesce the
affected workloads and review the evidence. The clean zero-backlog reconnect
case is the narrowest tested targeted-recovery condition.

Work on one affected host at a time. Record its brick processes first.

```bash
brick_pids() {
    python3 - <<'PY'
from pathlib import Path
for path in sorted(Path('/proc').glob('[0-9]*/cmdline')):
    try:
        if b'--process-name\x00brick\x00' in path.read_bytes():
            print(path.parent.name)
    except FileNotFoundError:
        pass
PY
}
brick_pids > "$incident/brick-pids-before.txt"
```

Terminate only the SHD PID already identified in step 3. The following command
revalidates its identity and waits at most ten seconds for that process to exit.

```bash
python3 - "$shd_pid" <<'PY'
from pathlib import Path
import os
import signal
import sys
import time
pid = int(sys.argv[1])
if pid <= 1 or b'--process-name\x00glustershd\x00' not in Path(f'/proc/{pid}/cmdline').read_bytes():
    raise SystemExit('PID is not a verified Gluster self-heal daemon')
os.kill(pid, signal.SIGTERM)
for attempt in range(50):
    if not Path(f'/proc/{pid}').exists():
        print('Verified SHD exited', pid)
        break
    time.sleep(0.2)
else:
    raise SystemExit('SHD did not exit. Stop and investigate before continuing')
PY
```

After successful exit, issue the following from that host for each volume served
by the terminated PID. Re-read the PID files to identify the new SHD process.

```bash
gluster volume start "$volume" force
gluster volume status "$volume"
brick_pids > "$incident/brick-pids-after.txt"
diff -u "$incident/brick-pids-before.txt" "$incident/brick-pids-after.txt"
```

An unexpected brick PID change requires review before proceeding to another
host. Recheck the new SHD's active connections using step 3. Allow up to three
minutes for reconnection, recording intermediate results. If the expected
connections remain absent, stop and escalate with the collected evidence.
Service-wide restarts, quorum changes, volume membership changes and replica
selection require their own maintenance or data-recovery procedure.

## 5. Verify complete recovery and restore workloads

Trigger and check healing for every affected volume from a healthy member.

```bash
gluster volume heal "$volume"
gluster volume heal "$volume" info
gluster volume heal "$volume" info split-brain
gluster volume status "$volume"
gluster peer status
```

Recovery requires all expected peers connected, all bricks online on their
intended mounts, all active SHD connections restored, zero pending heal entries
and zero split-brain entries. Require two successful observations one minute
apart before recording storage recovery. Incomplete queries keep recovery open.

Use the Engine to reactivate storage or resume workloads that were deliberately
quiesced, then verify guest/application operation. If a VM remains paused or has
guest I/O errors, review its Engine events and guest logs and follow its normal
restart/recovery procedure. Validate application-level durable records or known
checksums after an interruption. Changes in guest availability are recorded
separately from storage healing completion.

Close the incident with the affected topology, fault interval, commands and hosts
changed, before/after process and heal evidence, workload checks, and recovery
timestamps. Hand those facts to the operator's external alerting system.

## References

- [Gluster self-heal troubleshooting](https://docs.gluster.org/en/latest/Troubleshooting/troubleshooting-afr/)
- [Gluster statedump procedure](https://docs.gluster.org/en/main/Troubleshooting/statedump/)
- [Gluster volume management](https://docs.gluster.org/en/latest/Administrator-Guide/Managing-Volumes/)
- [Recorded recovery evidence](round2-results.md)
