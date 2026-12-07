#!/usr/bin/env python3
"""Start the fresh replacement hosted Engine on the isolated handoff network."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess

from engine_upgrade_lab import run, sha256
from stage_handoff_replacement import MAC as HOST_MAC, NAME, PRIVATE
from stage_old_hosted_engine_hosts import ENGINE


UNIT = 'nr-fullha-new-native'
ENGINE_MAC = '52:54:00:ec:93:10'
APPLIANCE = 'ha-appliance-456-native-answers.qcow2'
ROLE = Path('/usr/share/ansible/collections/ansible_collections/ovirt/ovirt/roles/hosted_engine_setup')
ROLE_PATCH = 'afd171bdb9a0fb12a25d288b2135c178096c56861712c8fa95beec0b984e3cf2'
RESTORE_STAGE = 'e489da8d7cd061f3e3ac2348bcadddeb3161dd9f816ca026a17a907b1b42695a'


def add_restore_hook(private):
    task = ROLE / 'tasks/bootstrap_local_vm/03_engine_initial_tasks.yml'
    original = task.read_bytes()
    anchor = b'        - ansible.builtin.include_tasks: ../restore_backup.yml\n'
    if hashlib.sha256(original).hexdigest() != RESTORE_STAGE or original.count(anchor) != 1:
        raise RuntimeError('Installed restore role differs from the reviewed package')
    for name in ('modernize_engine_p12.py', 'full_handoff_restore_guard.py', 'patch_compat_ovn.py'):
        if not (private / name).is_file():
            raise RuntimeError('Missing reviewed post-restore conversion script')
    hook = b'''        - name: Stage identity-preserving conversion inside temporary Engine
          ansible.builtin.file:
            path: /root/nr-fullha-conversion
            state: directory
            mode: '0700'
        - name: Copy conversion payload to temporary Engine
          ansible.builtin.copy:
            src: '/root/nr-fullha-new/{{ item.source }}'
            dest: '/root/nr-fullha-conversion/{{ item.dest }}'
            mode: '0600'
          loop:
            - {source: modernize_engine_p12.py, dest: modernize_engine_p12.py}
            - {source: full_handoff_restore_guard.py, dest: restore_engine_backup.py}
            - {source: patch_compat_ovn.py, dest: patch_compat_ovn.py}
        - name: Convert only the restored temporary Engine PKCS#12 copies
          ansible.builtin.command: /usr/bin/python3 /root/nr-fullha-conversion/modernize_engine_p12.py
        - name: Correct missing OVN provider handling on the isolated replacement
          ansible.builtin.command: /usr/bin/python3 /root/nr-fullha-conversion/patch_compat_ovn.py
        - name: Resolve the retained EL8 host records within quarantine
          ansible.builtin.blockinfile:
            path: /etc/hosts
            mode: '0644'
            marker: '# {mark} NORTHRACK HANDOFF LAB HOSTS'
            block: |
              172.31.243.21 nr-fullha-el8-21.rehearsal.test
              172.31.243.22 nr-fullha-el8-22.rehearsal.test
              172.31.243.23 nr-fullha-el8-23.rehearsal.test
'''
    (private / '03_engine_initial_tasks.original.yml').write_bytes(original)
    task.write_bytes(original.replace(anchor, anchor + hook))


def deploy():
    if os.geteuid() or socket.gethostname() != NAME + '.rehearsal.test':
        raise RuntimeError('Expected the isolated replacement deployment fixture')
    os.umask(0o077)
    nic = Path('/sys/class/net/eth0/address')
    if nic.read_text().strip() != HOST_MAC or socket.gethostbyname('ovirt-mgr.ecboces.org') != ENGINE:
        raise RuntimeError('Unexpected replacement identity')
    if any(run('ip', family, 'route', 'show', 'default').stdout.strip() for family in ('-4', '-6')):
        raise RuntimeError('Replacement fixture has a default route')
    private = Path(PRIVATE)
    archive = private / APPLIANCE
    backup = private / 'frozen-old.backup'
    if (private / 'vars.json').exists() or Path('/etc/ovirt-hosted-engine/hosted-engine.conf').exists():
        raise RuntimeError('Review the previous deployment before any retry')
    if sha256(archive) != (private / 'appliance.sha256').read_text().split()[0]:
        raise RuntimeError('Unexpected replacement appliance checksum')
    if sha256(backup) != (private / 'frozen-old.backup.sha256').read_text().split()[0]:
        raise RuntimeError('Fresh backup checksum mismatch')

    # Keep host-add inside its native login-token lifetime on this fixture.
    task = ROLE / 'tasks/bootstrap_local_vm/05_add_host.yml'
    original = task.read_bytes()
    before = b'        reboot_after_installation: false\n      async: 1\n      poll: 0\n'
    after = b'        reboot_after_installation: false\n        wait: false\n'
    if hashlib.sha256(original).hexdigest() != ROLE_PATCH or original.count(before) != 1:
        raise RuntimeError('Installed host-add task differs from the rehearsed package')
    (private / '05_add_host.original.yml').write_bytes(original)
    add_restore_hook(private)
    task.write_bytes(original.replace(before, after))

    # Only the temporary VM and known isolated management endpoints can
    # communicate through this fixture's nested NAT during the deployment.
    rules = '''table inet nr_fullha_new_bootstrap {
  chain forward_guard {
    type filter hook forward priority -20; policy accept;
    iifname "virbr0" ip saddr 192.168.222.0/24 ip daddr {172.31.243.21,172.31.243.22,172.31.243.23,172.31.243.31} accept
    iifname "virbr0" counter drop
    oifname "virbr0" ct state established,related accept
    oifname "virbr0" counter drop
  }
}
'''
    run('nft', '-c', '-f', '-', input=rules)
    run('nft', '-f', '-', input=rules)
    run('ip', '-4', 'route', 'add', '192.168.222.1/32', 'via', '172.31.243.1',
        'dev', 'eth0', 'onlink', 'table', '222')
    run('ip', '-4', 'rule', 'add', 'priority', '22000', 'to', '192.168.222.1/32', 'lookup', '222')
    settings = {
        'ansible_python_interpreter': '/usr/bin/python3',
        'he_fqdn': 'ovirt-mgr.ecboces.org', 'he_host_address': NAME + '.rehearsal.test',
        'he_host_name': NAME, 'he_bridge_if': 'eth0', 'he_gateway': '172.31.243.1',
        'he_network_test': 'none', 'he_force_ip4': True, 'he_dns_addr': [],
        'he_vm_ip_addr': ENGINE, 'he_vm_ip_prefix': 24, 'he_vm_mac_addr': ENGINE_MAC,
        'he_storage_if': 'storage106', 'he_domain_type': 'glusterfs',
        'he_storage_domain_addr': '172.31.242.21', 'he_storage_domain_path': '/nr-fullha-new',
        'he_storage_domain_name': 'nr-fullha-new',
        'he_mount_options': 'backup-volfile-servers=172.31.242.22:172.31.242.23',
        'he_data_center': 'nr-fullha-el9', 'he_cluster': 'nr-fullha-el9',
        'he_data_center_comp_version': '4.7', 'he_cluster_comp_version': '4.7',
        'he_cluster_cpu_type': 'Intel Haswell Family', 'he_offline_deployment': True,
        'he_remove_appliance_rpm': False, 'he_enable_keycloak': False, 'he_pause_before_engine_setup': True,
        'he_pause_after_failed_add_host': False, 'he_appliance': str(archive),
        'he_appliance_password': secrets.token_urlsafe(36),
        'he_root_ssh_pubkey': (private / 'operator.pub').read_text().strip(),
        'he_admin_username': 'admin@internal',
        'he_admin_password': (private / 'admin').read_text().strip(),
        'he_restore_from_file': str(backup), 'he_disk_size_GB': 105,
        'he_mem_size_MB': 8192, 'he_vcpus': 4,
    }
    variables = private / 'vars.json'
    variables.write_text(json.dumps(settings) + '\n')
    with (private / 'bootstrap.log').open('xb') as output:
        subprocess.run(['ansible-playbook', '-i', 'localhost,',
                        '/usr/share/ovirt-hosted-engine-setup/he_ansible/trigger_role.yml',
                        '--extra-vars', '@' + str(variables)],
                       env={**os.environ, 'ANSIBLE_LOG_PATH': str(private / 'ansible.log')},
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=5400)


if __name__ == '__main__':
    deploy()
