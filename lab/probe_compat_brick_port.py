#!/usr/bin/env python3
"""Briefly probe an unused brick port across both isolated fixture networks."""
import json
import os
import subprocess

from restore_engine_backup import PRIVATE, isolation


def ssh(name, command):
    return ['ssh', '-n', '-i', '/etc/pki/ovirt-engine/keys/engine_id_rsa', '-o', 'BatchMode=yes',
            '-o', 'ConnectTimeout=8', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'UserKnownHostsFile=' + str(PRIVATE / 'compat-known-hosts'), 'root@' + name, command]


def main():
    if os.geteuid():
        raise SystemExit('Run as root in the isolated Engine')
    os.umask(0o077)
    isolation()
    receipt = PRIVATE / 'brick-port-boundary.json'
    receipt.unlink(missing_ok=True)
    server_code = '''import json,socket
s=socket.socket(); s.settimeout(20); s.bind(('0.0.0.0',55000)); s.listen(2)
print('LISTENING',flush=True)
accepted=[]
try:
    for _ in range(2):
        c,a=s.accept(); accepted.append(a[0]); c.close()
        if a[0]=='172.31.242.21': break
finally:
    s.close()
print(json.dumps({'accepted_sources':accepted}),flush=True)
'''
    # Binding fails if the port is occupied; no existing process is stopped.
    server = subprocess.Popen(ssh('el9b.rehearsal.test',
        "timeout 25 python3 -u - <<'NR_PY'\n" + server_code + 'NR_PY\n'),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        if server.stdout.readline().strip() != 'LISTENING':
            raise RuntimeError('Unused test-port listener did not start')
        client_code = '''import json,socket
reachable={}
for name,address in [('management','172.31.241.22'),('storage','172.31.242.22')]:
    try:
        s=socket.create_connection((address,55000),timeout=2); s.close(); reachable[name]=True
    except OSError:
        reachable[name]=False
print(json.dumps(reachable))
'''
        client = subprocess.run(ssh('el9a.rehearsal.test',
            "timeout 15 python3 - <<'NR_PY'\n" + client_code + 'NR_PY\n'),
            capture_output=True, text=True, check=True, timeout=30)
        reachable = json.loads(client.stdout)
        output, errors = server.communicate(timeout=30)
        if server.returncode:
            raise RuntimeError('Listener failed: ' + errors[-500:])
        observed = json.loads(output)
        if reachable != {'management': False, 'storage': True} or observed['accepted_sources'] != ['172.31.242.21']:
            raise RuntimeError('Brick-port boundary did not match the intended policy')
        result = {'status': 'PASS', 'port': 55000, 'reachable': reachable,
                  'accepted_sources': observed['accepted_sources'], 'listener_stopped': True,
                  'storage_files_written': False, 'production_modified': False}
        receipt.write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps(result), flush=True)
    finally:
        if server.poll() is None:
            server.terminate()
            server.communicate(timeout=30)


if __name__ == '__main__':
    main()
