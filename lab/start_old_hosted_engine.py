#!/usr/bin/env python3
"""Stage and start the isolated 4.4.8.6 hosted-Engine installer."""
import json
import os
from pathlib import Path
import secrets
import shlex
import socket
import subprocess
import sys
import time

from engine_upgrade_lab import STATE, run, sha256
from stage_old_hosted_engine_hosts import CASE, DOMAIN, ENGINE, VOLUME, fixture, isolation, remote


PRIVATE = '/root/nr-fullha-old'
UNIT = 'nr-fullha-old-native'
MAC = '52:54:00:ec:83:10'
FIRST = 21


def fixture_main():
    if (os.geteuid() or socket.gethostname() != DOMAIN[FIRST] + '.rehearsal.test'
            or socket.gethostbyname('ovirt-mgr.ecboces.org') != ENGINE):
        raise RuntimeError('Expected the isolated legacy deployment fixture')
    os.umask(0o077)
    # EL8 runs Python 3.6, whose subprocess API predates capture_output and text.
    def local(*args, input=None):
        return subprocess.check_output(args, input=input, universal_newlines=True, timeout=30)

    for family in ('-4', '-6'):
        if local('ip', family, 'route', 'show', 'default').strip():
            raise RuntimeError('Unexpected default route')
    private = Path(PRIVATE)
    archive = private / 'old-ha-appliance.ova'
    if sha256(archive) != (private / 'appliance.sha256').read_text().strip():
        raise RuntimeError('Old appliance failed transfer verification')
    if (private / 'vars.json').exists():
        previous = (private / 'bootstrap.log').read_text()
        repository_failure = ('Failed to download metadata for repo' in previous
                              and 'Install oVirt Hosted Engine packages' in previous)
        appliance_repo_failure = ('Failed to download metadata for repo' in previous
                                  and 'engine_setup : Install oVirt Engine package' in previous)
        archive_permissions = ('Cannot access storage file' in previous and 'Permission denied' in previous
                               and 'Create local VM' in previous)
        prefix_retry = ('Search again with another prefix' in previous
                        and 'TASK [ovirt.ovirt.hosted_engine_setup : Create local VM]' not in previous)
        if (not (repository_failure or appliance_repo_failure or archive_permissions or prefix_retry)
                or local('virsh', '-c', 'qemu:///system', 'list', '--all', '--name').strip()
                or not Path('/etc/yum.repos.d/nr-retained.repo').exists()):
            raise RuntimeError('Review prior native deployment before retry')
        suffixes = ((appliance_repo_failure, 'appliance-repo'), (repository_failure, 'offline-repo'),
                    (archive_permissions, 'archive-permissions'), (prefix_retry, 'prefix-reset'))
        suffix = next(name for applies, name in suffixes if applies)
        (private / 'bootstrap.log').rename(private / ('bootstrap-before-' + suffix + '.log'))
        launch(private)
        return
    rules = '''table inet nr_fullha_bootstrap {
  chain forward_guard {
    type filter hook forward priority -20; policy accept;
    iifname "virbr0" ip saddr 192.168.222.0/24 ip daddr {172.31.243.21,172.31.243.22,172.31.243.23} accept
    iifname "virbr0" counter drop
    oifname "virbr0" ct state established,related accept
    oifname "virbr0" counter drop
  }
}
'''
    local('nft', '-c', '-f', '-', input=rules)
    local('nft', '-f', '-', input=rules)
    local('ip', '-4', 'route', 'add', '192.168.222.1/32', 'via', '172.31.243.1',
        'dev', 'eth0', 'onlink', 'table', '222')
    local('ip', '-4', 'rule', 'add', 'priority', '22000', 'to', '192.168.222.1/32', 'lookup', '222')
    admin = 'Nr44!' + secrets.token_urlsafe(32)
    (private / 'admin').write_text(admin + '\n')
    config = {
        'ansible_python_interpreter': '/usr/libexec/platform-python',
        'he_fqdn': 'ovirt-mgr.ecboces.org', 'he_host_address': DOMAIN[FIRST] + '.rehearsal.test',
        'he_host_name': DOMAIN[FIRST], 'he_bridge_if': 'eth0', 'he_gateway': '172.31.243.1',
        'he_network_test': 'none', 'he_force_ip4': True, 'he_dns_addr': [],
        'he_vm_ip_addr': ENGINE, 'he_vm_ip_prefix': 24, 'he_vm_mac_addr': MAC,
        'he_storage_if': 'eth0', 'he_domain_type': 'glusterfs',
        'he_storage_domain_addr': '172.31.243.22', 'he_storage_domain_path': '/' + VOLUME,
        'he_storage_domain_name': VOLUME, 'he_mount_options': 'backup-volfile-servers=172.31.243.21:172.31.243.23',
        'he_data_center': 'nr-fullha-el8', 'he_cluster': 'nr-fullha-el8',
        'he_data_center_comp_version': '4.6', 'he_cluster_comp_version': '4.6',
        'he_cluster_cpu_type': 'Intel Haswell Family', 'he_offline_deployment': True,
        'he_remove_appliance_rpm': False, 'he_pause_before_engine_setup': True,
        'he_pause_after_failed_add_host': False, 'he_appliance_ova': str(archive),
        'he_appliance_password': secrets.token_urlsafe(36),
        'he_root_ssh_pubkey': (private / 'operator.pub').read_text().strip(),
        'he_admin_username': 'admin@internal', 'he_admin_password': admin,
        'he_disk_size_GB': 60, 'he_mem_size_MB': 8192, 'he_vcpus': 4,
    }
    variables = private / 'vars.json'
    variables.write_text(json.dumps(config) + '\n')
    launch(private)


def launch(private):
    with (private / 'bootstrap.log').open('xb') as output:
        subprocess.run(['ansible-playbook', '-i', 'localhost,',
                        '/usr/share/ovirt-hosted-engine-setup/ansible/trigger_role.yml',
                        '--extra-vars', '@' + str(private / 'vars.json')],
                       env={**os.environ, 'ANSIBLE_LOG_PATH': str(private / 'ansible.log')},
                       stdout=output, stderr=subprocess.STDOUT, check=True, timeout=5400)


def send(path, target, timeout=600):
    argv = remote(FIRST, 'install -m 0600 /dev/stdin ' + shlex.quote(PRIVATE + '/' + target))
    argv.remove('-n')
    with path.open('rb') as data:
        subprocess.run(argv, stdin=data, check=True, timeout=timeout)


def host_main():
    if os.geteuid() or socket.gethostname().split('.')[0] != 'north32':
        raise RuntimeError('Expected the isolated rehearsal hypervisor')
    os.umask(0o077)
    isolation()
    markers = ('old-storage.json', 'old-ha-appliance.ova.sha256')
    for _ in range(160):
        if all((CASE / file).is_file() for file in markers):
            break
        for unit in ('nr-fullha-stage-old', 'nr-fullha-build-old-retry'):
            state = run('systemctl', 'show', unit, '-p', 'Result', '--value').stdout.strip()
            if state not in ('', 'success'):
                raise RuntimeError(unit + ' must pass before native deployment')
        time.sleep(10)
    else:
        raise RuntimeError('Old hosted Engine prerequisites missed their deadline')
    if json.loads((CASE / markers[0]).read_text()).get('status') != 'PASS':
        raise RuntimeError('Expected verified old Gluster storage')
    fixture(FIRST, 'install -d -m 0700 ' + PRIVATE)
    send(CASE / 'old-ha-appliance.ova', 'old-ha-appliance.ova', 1200)
    digest = (CASE / markers[1]).read_text().split()[0]
    if len(digest) != 64:
        raise RuntimeError('Expected a SHA-256 digest')
    argv = remote(FIRST, 'install -m 0600 /dev/stdin ' + PRIVATE + '/appliance.sha256')
    argv.remove('-n')
    run(*argv, input=digest + '\n')
    for file in (Path(__file__), Path(__file__).with_name('engine_upgrade_lab.py'),
                 Path(__file__).with_name('stage_old_hosted_engine_hosts.py'), STATE / 'operator.pub'):
        send(file, file.name)
    context = fixture(FIRST, 'id -Z')
    if context != 'unconfined_u:unconfined_r:unconfined_t:s0-s0:c0.c1023':
        raise RuntimeError('Unexpected sudo SELinux context')
    print(fixture(FIRST, f'systemd-run --unit={UNIT} --property=RuntimeMaxSec=5500 '
                         f'--property=SELinuxContext={context} /usr/bin/python3 {PRIVATE}/{Path(__file__).name} fixture'),
          flush=True)


if __name__ == '__main__':
    {'stage': host_main, 'fixture': fixture_main}[sys.argv[1]]()
