import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / 'lab'))
from verify_compat_coexistence import memberships_healthy


class PeerAcceptanceTests(unittest.TestCase):
    def healthy(self):
        return {'el9a': [{'hostname': 'el9b.rehearsal.test', 'connected': True, 'state_number': '3'}],
                'el9b': [{'hostname': 'el9a.rehearsal.test', 'connected': True, 'state_number': '3'}]}

    def test_expected_connected_peers_are_accepted(self):
        self.assertTrue(memberships_healthy(self.healthy()))

    def test_up_hosts_without_peer_membership_are_insufficient(self):
        self.assertFalse(memberships_healthy({}))
        self.assertFalse(memberships_healthy({'el9a': [], 'el9b': []}))

    def test_disconnected_or_incomplete_peer_is_rejected(self):
        for field, value in [('connected', False), ('state_number', '2')]:
            peers = self.healthy()
            peers['el9b'][0][field] = value
            self.assertFalse(memberships_healthy(peers))

    def test_connected_wrong_host_is_rejected(self):
        peers = self.healthy()
        peers['el9b'][0]['hostname'] = 'el8a.rehearsal.test'
        self.assertFalse(memberships_healthy(peers))

    def test_unexpected_additional_peer_is_rejected(self):
        peers = self.healthy()
        peers['el9b'].append(copy.deepcopy(peers['el9b'][0]))
        self.assertFalse(memberships_healthy(peers))

    def test_replica_three_requires_every_expected_peer(self):
        names = ('el9a','el9b','el9c')
        peers = {name:[{'hostname':other+'.rehearsal.test','connected':True,'state_number':'3'}
                       for other in names if other!=name] for name in names}
        self.assertTrue(memberships_healthy(peers))
        peers['el9c'].pop()
        self.assertFalse(memberships_healthy(peers))
