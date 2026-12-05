from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / 'lab'))
from compat_runtime import storage_peers_healthy


class StorageAliasTests(unittest.TestCase):
    def xml(self, addresses, connected='1', result='0'):
        return '<cliOutput><opRet>'+result+'</opRet><peerStatus>'+''.join(
            '<peer><hostname>'+address+'</hostname><connected>'+connected+'</connected><state>3</state></peer>'
            for address in addresses)+'</peerStatus></cliOutput>'

    def test_all_storage_peers_registered(self):
        addresses={'172.31.242.21','172.31.242.23'}
        self.assertTrue(storage_peers_healthy(self.xml(addresses),addresses))

    def test_management_membership_does_not_prove_storage_alias_registration(self):
        self.assertFalse(storage_peers_healthy(self.xml(['el9a.rehearsal.test','172.31.242.23']),
                                             {'172.31.242.21','172.31.242.23'}))

    def test_alias_can_be_reported_under_alternate_hostnames(self):
        xml=self.xml(['el9a.rehearsal.test']).replace('</peer>',
            '<hostnames><hostname>172.31.242.21</hostname></hostnames></peer>')
        self.assertTrue(storage_peers_healthy(xml,{'172.31.242.21'}))

    def test_disconnected_extra_and_failed_reports_are_rejected(self):
        expected={'172.31.242.21'}
        for xml in (self.xml(expected,connected='0'),self.xml(expected,result='-1'),
                    self.xml(['172.31.242.21','172.31.242.23'])):
            self.assertFalse(storage_peers_healthy(xml,expected))
