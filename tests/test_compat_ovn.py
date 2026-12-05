import importlib.util
from pathlib import Path
import sys
import unittest
try:
    from jinja2 import Environment, StrictUndefined
except ModuleNotFoundError:
    Environment = StrictUndefined = None

sys.path.insert(0, str(Path(__file__).parents[1] / 'lab'))
import patch_compat_ovn as patch


@unittest.skipUnless(Environment, 'Run OVN guard tests in the Ansible-equipped Engine environment')
class OvnGuardTests(unittest.TestCase):
    def render(self, values):
        return Environment(undefined=StrictUndefined).from_string('{{ ' + patch.PRESENT + ' }}').render(omit='OMITTED', **values)

    def test_absent_provider_skips(self):
        self.assertEqual(self.render({}), 'False')

    def test_empty_null_and_omit_skip(self):
        for value in ('', '   ', None, 'OMITTED'):
            self.assertEqual(self.render({'ovn_central': value}), 'False')

    def test_configured_ipv4_and_ipv6_remain_enabled(self):
        for value in ('172.31.241.10', '2001:db8::10'):
            self.assertEqual(self.render({'ovn_central': value}), 'True')

    def test_unexpected_packaged_structure_rejected(self):
        with self.assertRaises(ValueError):
            patch.corrected('unrecognized vendor task')
