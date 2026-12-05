#!/usr/bin/env python3
"""Verify post-workload host, domain and Gluster health without injecting faults."""
import json
from pathlib import Path

from compat_runtime import guard, connect, ssh, save, wait, STATE, EL9


def main():
    guard()
    lifecycle=json.loads((STATE/'lifecycle.json').read_text())
    if lifecycle['status']!='PASS':
        raise RuntimeError('Complete workload lifecycle acceptance first')
    health_source=Path('/opt/northrack-rehearsal/lab/gluster_health_candidate.py').read_text()
    host_source=Path('/opt/northrack-rehearsal/lab/host_check_candidate.py').read_text()
    results={}
    host_checks={}
    for name in EL9:
        ssh(name,'cat > /opt/northrack-compat/lab/host_check_candidate.py',stdin=host_source)
        checked=json.loads(ssh(name,'python3 /opt/northrack-compat/lab/host_check_candidate.py /etc/northrack/host.json --engine-managed').stdout)
        if not checked['passed']:
            raise RuntimeError('Managed-host readiness failed on '+name)
        host_checks[name]=checked
        ssh(name,'cat > /opt/northrack-compat/lab/gluster_health_candidate.py',stdin=health_source)
        program="import sys,json; sys.path.insert(0,'/opt/northrack-compat/lab'); import gluster_health_candidate as h; print(json.dumps(h.inspect_volume('nr-compat-vm')))"
        def inspect():
            result=json.loads(ssh(name,"python3 - <<'NR_PY'\n"+program+'\nNR_PY\n').stdout)
            return result
        value=wait(inspect,lambda v:v['pending']==0 and v['split_brain']==0 and v['connected'],
                   'zero backlog and connected self-heal clients on '+name,120)
        if len(value['heal_clients'])!=3:
            raise RuntimeError('Expected three heal clients on each replica')
        results[name]=value
    with connect() as connection:
        system=connection.system_service()
        expected={'nr-compat-'+name for name in (*EL9,'el8a')}
        hosts=[h for h in system.hosts_service().list() if h.name in expected]
        if len(hosts)!=4 or any(h.status.value!='up' for h in hosts):
            raise RuntimeError('All old/new compatibility fixtures must remain Up')
        saved=json.loads((STATE/'vm.json').read_text())
        vm=system.vms_service().vm_service(saved['vm_id']).get()
        if vm.name!='nr-compat-workload' or vm.cluster.id!=saved['cluster_id'] or vm.status.value!='up':
            raise RuntimeError('Disposable workload must remain Up in its test cluster')
        storage=json.loads((STATE/'storage-domain.json').read_text())
        attached=system.data_centers_service().data_center_service(storage['data_center_id']).storage_domains_service()
        if attached.storage_domain_service(storage['id']).get().status.value!='active':
            raise RuntimeError('Workload storage domain is not Active')
        legacy=next(h for h in hosts if h.name=='nr-compat-el8a')
        legacy_cluster=system.clusters_service().cluster_service(legacy.cluster.id).get()
        old_domains=system.data_centers_service().data_center_service(legacy_cluster.data_center.id).storage_domains_service().list()
        if any(d.id==storage['id'] for d in old_domains):
            raise RuntimeError('Workload domain was unexpectedly attached to legacy data center')
        result={'status':'PASS','stage':'post-workload-integration-health',
                'vm':{'id':vm.id,'name':vm.name,'status':vm.status.value,'host_id':vm.host.id},
                'managed_host_checks':host_checks,
                'hosts':[{'name':h.name,'status':h.status.value,'vdsm':h.version.full_version} for h in hosts],
                'gluster':results,'storage_domain_status':'active','legacy_domain_attached':False,
                'faults_injected':False,'production_modified':False}
        save('postcheck.json',result); print(json.dumps(result),flush=True)


if __name__=='__main__':
    main()
