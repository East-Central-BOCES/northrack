import importlib.util
import json
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / 'tools' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


discovery = load('discover_host')
renderer = load('render_preseed')
storage = load('storage')


class DiscoveryTests(unittest.TestCase):
    def run_fixture(self, root_device='/dev/sda', data_devices=('/dev/sdb', '/dev/sdc'), mtu=9000):
        def run(*args):
            if args[0] == 'findmnt':
                mount = args[args.index('--mountpoint') + 1]
                if mount == '/':
                    return '/dev/sda2'
                index = ('/storage/hdd1', '/storage/ssd1').index(mount)
                return data_devices[index] + '2 xfs uuid-' + str(index)
            if args[0] == 'lsblk':
                device = args[-1]
                parent = root_device if device == '/dev/sda2' else device[:-1]
                return json.dumps({'blockdevices': [{'name': parent, 'type': 'disk'}]})
            if args[-1] == 'vlan':
                return json.dumps([{'ifname': 'custom106', 'link': 'custombond', 'mtu': mtu,
                                    'linkinfo': {'info_data': {'id': 106}}}])
            return json.dumps([{'mtu': mtu}])
        aliases = [Path('/dev/disk/by-id/dynamic-one'), Path('/dev/disk/by-id/dynamic-two')]
        def resolve(path, strict=False):
            if path in aliases:
                return Path(data_devices[aliases.index(path)])
            return path
        with patch.object(discovery, 'run', side_effect=run), \
                patch.object(Path, 'iterdir', return_value=iter(aliases)), \
                patch.object(Path, 'resolve', resolve):
            # iterdir must return a fresh iterator for each discovered device.
            with patch.object(Path, 'iterdir', side_effect=lambda: iter(aliases)):
                return discovery.discover()

    def test_runtime_discovery_uses_arbitrary_drive_and_interface_names(self):
        result = self.run_fixture(data_devices=('/dev/sdd', '/dev/sde'))
        self.assertFalse(result['allow_format'])
        self.assertEqual(result['storage_parent'], 'custombond')
        self.assertEqual([d['mount'] for d in result['disks']], ['/storage/hdd1', '/storage/ssd1'])

    def test_root_and_duplicate_data_disks_are_rejected(self):
        for devices in (('/dev/sda', '/dev/sdc'), ('/dev/sdb', '/dev/sdb')):
            with self.subTest(devices=devices), self.assertRaises(ValueError):
                self.run_fixture(data_devices=devices)

    def test_wrong_maas_storage_mtu_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'MTU'):
            self.run_fixture(mtu=1500)

    def test_shared_preseed_has_no_storage_or_network_override(self):
        template = (Path(__file__).parents[1] / 'deploy/curtin_userdata_rocky9.template').read_text()
        output = renderer.render(template, 'a' * 40)
        self.assertNotIn('north32', output)
        self.assertNotIn('/dev/disk/by-id/', output)


class MaasStorageTests(unittest.TestCase):
    def test_native_bios_partition_and_xfs_partition_are_reused(self):
        config = {'role': 'host', 'managed_by': 'maas', 'allow_format': False,
                  'disks': [{'by_id': '/dev/disk/by-id/runtime-disk', 'mount': '/storage/hdd1'}]}
        tree = {'blockdevices': [{'name': '/dev/sdc', 'type': 'disk', 'children': [
            {'name': '/dev/sdc1', 'type': 'part', 'fstype': None, 'mountpoints': [None]},
            {'name': '/dev/sdc2', 'type': 'part', 'fstype': 'xfs', 'uuid': 'runtime-uuid',
             'mountpoints': ['/storage/hdd1']},
        ]}]}
        def resolve(path, strict=False):
            return Path('/dev/sdc') if str(path).startswith('/dev/disk/by-id/') else path
        mounted = json.dumps({'filesystems': [{'uuid': 'runtime-uuid', 'fstype': 'xfs'}]})
        with patch.object(Path, 'resolve', resolve), \
                patch.object(Path, 'stat', return_value=SimpleNamespace(st_mode=stat.S_IFBLK)), \
                patch.object(storage, 'run', return_value=SimpleNamespace(stdout=json.dumps(tree))), \
                patch.object(storage.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=mounted)):
            facts = storage.inspect(config, False)
        self.assertTrue(facts[0]['ready'])
        self.assertEqual(facts[0]['partition'], '/dev/sdc2')

    def test_format_request_is_rejected_for_maas_storage(self):
        with self.assertRaisesRegex(ValueError, 'never be formatted'):
            storage.inspect({'managed_by': 'maas', 'allow_format': False}, True)


if __name__ == '__main__':
    unittest.main()
