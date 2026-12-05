#!/usr/bin/env python3
"""Retain a private lab Engine backup and a manifest-only public RPM archive.

Stage tools/accepted_set.py beside this script as accepted_set_for_ha.py.
The other lab imports must also be staged in /opt/northrack-rehearsal/lab.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import time

from compat_runtime import guard, connect
from compat_workload import probe, vm_service
from restore_engine_backup import PRIVATE

ROOT = PRIVATE / 'ha-20261205'
PACKAGES = Path('/var/lib/northrack-engine-rpms-456-complete')
MANIFEST = '48c391a6126c9ac5bd1dd56a6f81759f741d7ee8d3ef8517d323d4acbbd9e893'


def digest(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            value.update(block)
    return value.hexdigest()


def inventory(system):
    return {name:sorted(item.id for item in service.list()) for name,service in (
        ('vms',system.vms_service()),('templates',system.templates_service()),
        ('instance_types',system.instance_types_service()),('hosts',system.hosts_service()),
        ('storage_domains',system.storage_domains_service()),('clusters',system.clusters_service()),
        ('data_centers',system.data_centers_service()))}


def main():
    guard()
    if ROOT.exists():
        raise SystemExit('Recovery state exists; inspect before an explicit retry')
    ROOT.mkdir(mode=0o700)
    with connect() as connection:
        system=connection.system_service()
        if vm_service(system).get().status.value!='up':
            raise RuntimeError('Workload must be running before recovery checkpoint')
        before=inventory(system)
    witness=probe()
    (ROOT/'inventory.json').write_text(json.dumps(before,indent=2)+'\n')
    (ROOT/'witness.json').write_text(json.dumps(witness,indent=2)+'\n')
    ca_sha=digest(Path('/etc/pki/ovirt-engine/ca.pem'))
    backup=ROOT/'candidate-456.backup'
    started=time.monotonic()
    for mode in ('backup','verify'):
        args=['engine-backup','--mode='+mode,'--file='+str(backup),'--log='+str(ROOT/(mode+'.log'))]
        if mode=='backup': args.append('--scope=all')
        with (ROOT/(mode+'-output.log')).open('w') as log:
            subprocess.run(args,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
    backup.chmod(0o600)
    sys.path.insert(0,'/opt/northrack-rehearsal/lab')
    from accepted_set_for_ha import validate
    manifest=validate(PACKAGES,MANIFEST,'engine')
    # Only files named by the reviewed manifest are archived. No logs or keys
    # from the restored Engine's private configuration are included.
    archive=ROOT/'engine-456-rpms.tar.gz'
    with tarfile.open(archive,'w:gz',compresslevel=1) as tar:
        for name in ('manifest.json','ACCEPTED'):
            tar.add(PACKAGES/name,arcname=name,recursive=False)
        for section,folder in (('packages','rpms'),('keys','keys')):
            for entry in manifest[section]:
                tar.add(PACKAGES/folder/entry['filename'],arcname=folder+'/'+entry['filename'],recursive=False)
    archive.chmod(0o600)
    result={'status':'PASS','stage':'lab-ha-recovery-material',
            'backup_sha256':digest(backup),'backup_bytes':backup.stat().st_size,
            'rpm_archive_sha256':digest(archive),'rpm_archive_bytes':archive.stat().st_size,
            'rpm_manifest_sha256':MANIFEST,'rpm_count':len(manifest['packages']),
            'inventory_counts':{key:len(value) for key,value in before.items()},
            'ca_sha256':ca_sha,'witness':witness,
            'elapsed_seconds':round(time.monotonic()-started,1),
            'original_production_backup_replaced':False,'vm_disks_in_engine_backup':False,
            'self_hosted_ha_verified':False,'production_modified':False}
    (ROOT/'recovery-material.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
