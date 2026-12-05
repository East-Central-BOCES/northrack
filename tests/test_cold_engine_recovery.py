import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


LAB = Path(__file__).parents[1] / 'lab'
sys.path.insert(0, str(LAB))
spec = importlib.util.spec_from_file_location('cold_engine_recovery', LAB / 'cold_engine_recovery.py')
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)


class ColdRecoverySafetyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        material = {'backup_sha256': 'backup', 'rpm_archive_sha256': 'packages'}
        for name in ('recovery-material.json', 'offhost-verified.json'):
            (self.root / name).write_text(json.dumps(material))
        self.disk = self.root / 'restore-upgrade-attempt2.qcow2'
        self.mac = '52:54:00:ec:45:11'
        self.firewall = ('iifname "nrequar0" oifname != "nrequar0" counter drop\n'
                         'oifname "nrequar0" iifname != "nrequar0" counter drop\n')
        self.commands = []

    def run_command(self, *args, **kwargs):
        self.commands.append(args)
        if args[:2] == ('virsh', 'net-dumpxml'):
            output = ('<network><name>nr-engine-quarantine</name>'
                      '<bridge name="nrequar0"/><dns enable="no"/>'
                      '<ip address="172.31.241.1" netmask="255.255.255.0"/></network>')
        elif args[:2] == ('virsh', 'dumpxml'):
            output = ('<domain><devices><interface><source network="nr-engine-quarantine"/>'
                      f'<mac address="{self.mac}"/></interface><disk device="disk">'
                      f'<source file="{self.disk}"/></disk></devices></domain>')
        elif args[0] == 'nft':
            output = self.firewall
        else:
            self.fail('Unexpected operation during rejected recovery: ' + repr(args))
        return subprocess.CompletedProcess(args, 0, output, '')

    def reject(self, message):
        with patch.object(recovery, 'ROOT', self.root), patch.object(recovery, 'IMAGES', self.root), \
                patch.object(recovery.os, 'geteuid', return_value=0), \
                patch.object(recovery.os, 'umask'), \
                patch.object(recovery.socket, 'gethostname', return_value='north32.maas'), \
                patch.object(recovery, 'run', side_effect=self.run_command), \
                self.assertRaisesRegex((RuntimeError, SystemExit), message):
            recovery.main()
        self.assertFalse((self.root / 'original-engine.xml').exists())
        self.assertFalse((self.root / 'cold-recovery.json').exists())

    def test_unverified_offhost_backup_cannot_stop_engine(self):
        (self.root / 'offhost-verified.json').write_text('{}')
        self.reject('Off-host retention')
        self.assertEqual(self.commands, [])

    def test_unexpected_disk_cannot_stop_engine(self):
        self.disk = self.root / 'unrelated-engine.qcow2'
        self.reject('known rehearsal overlay')

    def test_wrong_domain_nic_cannot_stop_engine(self):
        self.mac = '52:54:00:00:00:01'
        self.reject('Unexpected standalone candidate identity')

    def test_missing_firewall_guard_cannot_stop_engine(self):
        self.firewall = 'table inet nr_engine_rehearsal {}'
        self.reject('forwarding guards are missing')

    def test_existing_copy_requires_explicit_review(self):
        (self.root / 'candidate-recovery-20261205.qcow2').touch()
        self.reject('Partial checkpoint exists')


if __name__ == '__main__':
    unittest.main()
