# Gluster monitoring acceptance

Run `tools/gluster_health.py --config /etc/northrack/monitoring.json` as root.
The root-only JSON config supplies `volumes` (the expected volume names) and
`expected_peers` (2 for the three-node pool). Explicit expected volumes prevent
an empty or incomplete pool from being reported healthy. Configure these after
the new Gluster volumes exist.

Install the provided health service and timer and enable the timer after
validating the check against the actual cluster. It emits one JSON report per
minute with host, UTC timestamp, check, status, peers, heal backlog, split-brain,
active SHD client connectivity, and recovery state. The syslog program name is
`northrack-health`. A failed or incomplete query reports `unknown` and cannot
produce recovery. A non-decreasing backlog for 15 minutes is critical. A
decreasing backlog is `healing`. Any split-brain or disconnected heal client
is critical. Recovery requires all checks healthy and backlog zero.

The receiver must alert on `critical` and `unknown`, detect missing reports
after three minutes using host identity and event time, and clear alerts only
on an explicit healthy recovery report. Buffered historical messages must not
be treated as current heartbeats. The check does not restart Gluster services
or resolve split-brain automatically.

Render the TLS forwarding example after the operator supplies receiver address,
port, certificate trust and any client-certificate requirements. Install
rsyslog-openssl from the accepted signed package set, verify receiver hostname
validation, validate rsyslog configuration, and test delivery and local queuing.
Private keys and credentials stay outside the public repository.

## Acceptance scenarios

- Disconnect one node. Require peer/brick and client-connectivity alerts.
- Restore networking while retaining a disconnected SHD client. The alert must
  persist even with zero pending heals and a running SHD process.
- Apply the reviewed targeted recovery procedure. Require all active SHD
  connections, zero backlog and zero split-brain before recovery notification.
- Stop the receiver temporarily. Verify queued reports and delivery after it
  returns, with correct event timestamps and missing-report detection.
- Fail or time out a query. Require unknown state or the receiver's missing
  heartbeat alert, and no false recovery.
- Verify a decreasing heal backlog is distinguished from a stalled backlog.

Live integration is pending the receiver configuration, created cluster topology,
and a successful test of the active statedump parser on the deployed Gluster build.
