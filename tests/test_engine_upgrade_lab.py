import ast
import importlib.util
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET


path = Path(__file__).parents[1] / 'lab/engine_upgrade_lab.py'
spec = importlib.util.spec_from_file_location('engine_upgrade_lab', path)
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)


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


if __name__ == '__main__':
    unittest.main()
