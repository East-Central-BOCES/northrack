import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch, MagicMock


path = Path(__file__).parents[1] / 'lab/restore_engine_backup.py'
spec = importlib.util.spec_from_file_location('restore_engine_backup', path)
restore = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restore)


class RestoreIsolationTests(unittest.TestCase):
    def check(self, gateway=False, dns=False, wrong_nic=False, connected=False):
        def output(args, **kwargs):
            if args == ['ip', '-j', 'address']:
                return json.dumps([{'ifname': 'lab0', 'address': 'wrong' if wrong_nic else '52:54:00:ec:45:11',
                                    'addr_info': [{'family': 'inet', 'local': '172.31.241.10'}]}])
            return json.dumps([{'dst': 'default', 'gateway': '172.31.241.1'}] if gateway else [])
        with patch.object(restore.socket, 'gethostname', return_value='ovirt-mgr'), \
                patch.object(restore.socket, 'gethostbyname', return_value='172.31.241.10'), \
                patch.object(restore.subprocess, 'check_output', side_effect=output), \
                patch.object(restore.Path, 'read_text', return_value='nameserver 1.1.1.1\n' if dns else '# isolated\n'), \
                patch.object(restore.socket, 'create_connection', **({'return_value': MagicMock()} if connected else {'side_effect': OSError('blocked')})):
            restore.isolation()

    def test_expected_isolation_passes(self):
        self.check()

    def test_default_route_rejected(self):
        with self.assertRaises(ValueError):
            self.check(gateway=True)

    def test_external_dns_rejected(self):
        with self.assertRaises(ValueError):
            self.check(dns=True)

    def test_wrong_nic_rejected(self):
        with self.assertRaises(ValueError):
            self.check(wrong_nic=True)

    def test_unexpected_connectivity_rejected(self):
        with self.assertRaises(ValueError):
            self.check(connected=True)
