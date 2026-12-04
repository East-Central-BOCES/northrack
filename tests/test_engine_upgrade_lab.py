import ast
import importlib.util
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET


path = Path(__file__).parents[1] / 'lab/engine_upgrade_lab.py'
spec = importlib.util.spec_from_file_location('engine_upgrade_lab', path)
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
sys.modules['engine_upgrade_lab'] = lab
restore_spec = importlib.util.spec_from_file_location('engine_restore_vm', path.with_name('engine_restore_vm.py'))
restore = importlib.util.module_from_spec(restore_spec)
restore_spec.loader.exec_module(restore)


class EngineLabTests(unittest.TestCase):
    def test_restored_engine_network_has_no_forwarding_or_dns(self):
        root = ET.fromstring(lab.network('quarantine', 'nrequar0', '172.31.241.1'))
        self.assertIsNone(root.find('forward'))
        self.assertEqual(root.find('dns').get('enable'), 'no')
        self.assertIsNone(root.find('ip/dhcp'))
        self.assertEqual(root.find('bridge').attrib, {'name': 'nrequar0', 'stp': 'on', 'delay': '0'})

    def test_only_explicit_builder_network_enables_nat(self):
        root = ET.fromstring(lab.network('build', 'nrebuild0', '172.31.240.1', nat=True))
        self.assertEqual(root.find('forward').get('mode'), 'nat')
        self.assertIsNone(root.find('forward/interface'))

    def test_helper_python_syntax(self):
        ast.parse(path.read_text())

    def test_restore_rejects_forwarding(self):
        document = lab.network('nr-engine-quarantine', 'nrequar0', '172.31.241.1', nat=True)
        with self.assertRaises(ValueError):
            restore.validate_network(document)

    def test_restore_rejects_wrong_bridge(self):
        document = lab.network('nr-engine-quarantine', 'production0', '172.31.241.1')
        with self.assertRaises(ValueError):
            restore.validate_network(document)

    def test_restore_accepts_expected_isolated_network(self):
        restore.validate_network(lab.network('nr-engine-quarantine', 'nrequar0', '172.31.241.1'))


if __name__ == '__main__':
    unittest.main()
