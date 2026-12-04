import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET


spec = importlib.util.spec_from_file_location('gluster_health', Path(__file__).parents[1] / 'tools/gluster_health.py')
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


class HealthTests(unittest.TestCase):
    def test_disconnected_active_client_cannot_be_hidden_by_old_graph(self):
        dump = ('[xlator.protocol.client.data-client-2.priv]\nconnected=0\n'
                '[oldgraph[0]]\n[xlator.protocol.client.data-client-2.priv]\nconnected=1\n')
        self.assertEqual(health.parse_connections(dump, 'data'), {'data-client-2': False})

    def test_incomplete_heal_report_is_an_error(self):
        with self.assertRaisesRegex(ValueError, 'expected heal bricks'):
            health.heal_entries(ET.fromstring('<cliOutput><healInfo><bricks/></healInfo></cliOutput>'), 3)

    def run_report(self, volume, previous=None, now=1000, peers_connected=True):
        peers = ET.fromstring('<cliOutput><peerStatus><peer><connected>' +
                             ('1' if peers_connected else '0') +
                             '</connected><state>3</state></peer></peerStatus></cliOutput>')
        with patch.object(health, 'xml_command', return_value=peers), \
                patch.object(health, 'inspect_volume', return_value=dict(volume)):
            return health.report({'volumes': ['data'], 'expected_peers': 1}, previous or {}, now)

    def test_process_running_with_disconnected_client_is_critical(self):
        result = self.run_report({'pending': 0, 'split_brain': 0, 'connected': False})
        self.assertEqual(result['status'], 'critical')
        self.assertFalse(result['recovered'])

    def test_recovery_requires_all_current_conditions_healthy(self):
        previous = {'status': 'critical'}
        healthy = {'pending': 0, 'split_brain': 0, 'connected': True}
        self.assertTrue(self.run_report(healthy, previous)['recovered'])
        self.assertFalse(self.run_report(healthy, previous, peers_connected=False)['recovered'])

    def test_stalled_backlog_is_critical_and_progress_resets_timer(self):
        previous = {'status': 'healing', 'volumes': {'data': {'pending': 10, 'last_progress': 0}}}
        result = self.run_report({'pending': 10, 'split_brain': 0, 'connected': True}, previous)
        self.assertEqual(result['status'], 'critical')
        result = self.run_report({'pending': 9, 'split_brain': 0, 'connected': True}, previous)
        self.assertEqual(result['status'], 'healing')


if __name__ == '__main__':
    unittest.main()
