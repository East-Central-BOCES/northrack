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

The operator handles alerting outside this project. The reporting contract
supports alerts on `critical` and `unknown`, missing-report detection
after three minutes using host identity and event time, and explicit healthy
recovery events for clearing incidents. Buffered historical messages must not
be treated as current heartbeats. The check does not restart Gluster services
or resolve split-brain automatically.

The operator selected `10.10.40.48:6514` over TCP with TLS. The collector uses
a self-signed certificate. Server certificate validation is disabled, and no
client certificate is required. Rsyslog uses OpenSSL mode 1 with anonymous
authentication. This provides encryption without authenticating the receiver.
Install rsyslog-openssl from the accepted signed package set, validate the
forwarding configuration, and test delivery and local queuing. The filter
forwards only messages from `northrack-health`.

On December 4 the forwarder was installed on north32 and the complete rsyslog
configuration passed `rsyslogd -N1`. The management route uses gateway
`10.11.0.1`, which returned ICMP host unreachable for `10.10.40.48` during the
TCP/6514 probe. A MAAS-controller probe timed out. Connectivity was restored
later that day. North32 negotiated TLS 1.2 with
`ECDHE-RSA-AES256-GCM-SHA384` under the selected policy, and rsyslog established
its forwarding connection. A new `check=transport`, `status=test` event was
submitted with ID `northrack-transport-20261204T224417Z`. The operator confirmed
the collector received that exact event, including its intact JSON payload.
End-to-end TLS syslog delivery is accepted. Monitoring-field extraction,
alert rules, missing-report detection and alert recovery are operator-owned.
Report correctness remains an acceptance test for the configured cluster.
Recurring checks are enabled after the
expected Gluster volumes and peer topology are configured.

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

In-project health acceptance is pending created cluster topology and a
successful test of the active statedump parser on the deployed Gluster build.
Use the [recovery runbook](GLUSTER-RECOVERY-RUNBOOK.md) for the operator procedure.
