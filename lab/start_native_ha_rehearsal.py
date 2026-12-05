#!/usr/bin/env python3
"""Start the packaged hosted-engine role up to its pre-restore pause."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess


PRIVATE = Path('/root/northrack-native-ha')
APPLIANCE = PRIVATE / 'ha-appliance-456.qcow2'
BACKUP = PRIVATE / 'candidate-456.backup'
ROLE = Path('/usr/share/ovirt-hosted-engine-setup/he_ansible')
READY = Path('/var/lib/northrack/compatibility-ready.json')
MAC = '52:54:00:ec:45:12'


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def main():
    if os.geteuid() or socket.gethostname() != 'el9d.rehearsal.test':
        raise SystemExit('Restricted to the isolated el9d fixture')
    os.umask(0o077)
    if output('systemd-detect-virt', '--vm') != 'kvm':
        raise SystemExit('Expected a disposable KVM guest')
    interfaces = json.loads(output('ip', '-j', 'address', 'show', 'dev', 'eth0'))
    expected = [(entry['local'], entry['prefixlen']) for entry in interfaces[0]['addr_info']
                if entry['family'] == 'inet']
    if interfaces[0]['address'] != '52:54:00:ec:46:18' or expected != [('172.31.241.24', 24)]:
        raise SystemExit('Unexpected lab management interface')
    for family in ('-4', '-6'):
        if json.loads(output('ip', '-j', family, 'route', 'show', 'default')):
            raise SystemExit('Deployment fixture must have no default route')
    resolver = Path('/etc/resolv.conf').read_text().splitlines()
    if any(line.split('#', 1)[0].strip().startswith('nameserver') for line in resolver):
        raise SystemExit('Unexpected resolver on the deployment fixture')
    if socket.gethostbyname('ovirt-mgr.ecboces.org') != '172.31.241.10':
        raise SystemExit('Engine FQDN does not resolve on quarantine')
    if json.loads(READY.read_text()).get('status') != 'PASS':
        raise SystemExit('Fixture provisioning has not passed')
    if BACKUP.exists() or (PRIVATE / 'vars.json').exists():
        raise SystemExit('Inspect prior state before starting another rehearsal')
    if PRIVATE.is_symlink() or PRIVATE.stat().st_mode & 0o077 or PRIVATE.stat().st_uid != 0:
        raise SystemExit('Expected a private deployment directory')
    with APPLIANCE.open('rb') as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != (PRIVATE / 'appliance.sha256').read_text().strip():
        raise SystemExit('Appliance transfer failed hash verification')
    image = json.loads(output('qemu-img', 'info', '--output=json', str(APPLIANCE)))
    if image['format'] != 'qcow2' or image.get('backing-filename') or image['virtual-size'] != 100 * 1024**3:
        raise SystemExit('Expected a standalone 100 GiB qcow2 appliance')
    stats = os.statvfs('/var/tmp')
    if stats.f_bavail * stats.f_frsize < APPLIANCE.stat().st_size + 12 * 1024**3:
        raise SystemExit('Insufficient room for the native temporary appliance copy')
    subprocess.run(['python3', '/opt/northrack-compat/tools/prepare_enrollment.py',
                    '/etc/northrack/host.json'], check=True, timeout=90)

    # The outer hypervisor already confines both fixture NICs. Restrict the
    # role's nested NAT bridge to the existing quarantine cluster as well.
    subnet = ipaddress.IPv4Network('192.168.222.0/24')
    rules = f'''table inet nr_ha_bootstrap {{
  chain forward_guard {{
    type filter hook forward priority -20; policy accept;
    iifname "virbr0" ip saddr {subnet} ip daddr {{172.31.241.21, 172.31.241.22, 172.31.241.23, 172.31.241.31}} accept
    iifname "virbr0" counter drop
    oifname "virbr0" ct state established,related accept
    oifname "virbr0" counter drop
  }}
}}
'''
    subprocess.run(['nft', '-c', '-f', '-'], input=rules, text=True, check=True)
    subprocess.run(['nft', '-f', '-'], input=rules, text=True, check=True)
    # The packaged prefix check expects a route through a gateway before it
    # creates virbr0. A main-table route overlaps libvirt's new subnet. Use
    # a separate policy table for only the bridge's future local address.
    gateway = str(subnet.network_address + 1) + '/32'
    subprocess.run(['ip', '-4', 'route', 'add', gateway, 'via', '172.31.241.1',
                    'dev', 'eth0', 'onlink', 'table', '222'], check=True)
    subprocess.run(['ip', '-4', 'rule', 'add', 'priority', '22000', 'to', gateway, 'lookup', '222'], check=True)
    secret = (PRIVATE / 'engine-admin').read_text().strip()
    root_key = (PRIVATE / 'operator.pub').read_text().strip()
    config = {
        'ansible_python_interpreter': '/usr/bin/python3',
        'he_fqdn': 'ovirt-mgr.ecboces.org', 'he_host_address': 'el9d.rehearsal.test',
        'he_host_name': 'nr-compat-el9d', 'he_bridge_if': 'eth0', 'he_gateway': '172.31.241.1',
        'he_network_test': 'none', 'he_force_ip4': True, 'he_dns_addr': [],
        'he_vm_ip_addr': '172.31.241.10', 'he_vm_ip_prefix': 24, 'he_vm_mac_addr': MAC,
        'he_storage_if': 'storage106', 'he_domain_type': 'glusterfs',
        'he_storage_domain_addr': '172.31.242.21', 'he_storage_domain_path': '/nr-compat-ha',
        'he_storage_domain_name': 'nr-compat-ha',
        'he_mount_options': 'backup-volfile-servers=172.31.242.22:172.31.242.23',
        'he_data_center': 'nr-compat-workload', 'he_cluster': 'nr-compat-workload',
        'he_data_center_comp_version': '4.7', 'he_cluster_comp_version': '4.7',
        'he_cluster_cpu_type': 'Intel Haswell Family', 'he_offline_deployment': True,
        'he_remove_appliance_rpm': False, 'he_enable_keycloak': False,
        'he_pause_before_engine_setup': True, 'he_pause_after_failed_add_host': False,
        'he_appliance': str(APPLIANCE), 'he_appliance_password': secrets.token_urlsafe(36),
        'he_root_ssh_pubkey': root_key, 'he_admin_username': 'admin@internal', 'he_admin_password': secret,
        'he_restore_from_file': str(BACKUP), 'he_disk_size_GB': 105, 'he_mem_size_MB': 8192, 'he_vcpus': 4,
    }
    variables = PRIVATE / 'vars.json'
    variables.write_text(json.dumps(config) + '\n')
    with (PRIVATE / 'bootstrap.log').open('xb') as log:
        subprocess.run(['ansible-playbook', '-i', 'localhost,', str(ROLE / 'trigger_role.yml'),
                        '--extra-vars', '@' + str(variables)],
                       env={**os.environ, 'ANSIBLE_LOG_PATH': str(PRIVATE / 'ansible.log')},
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=5400)


if __name__ == '__main__':
    main()
