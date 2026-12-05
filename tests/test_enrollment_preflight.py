import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / 'tools'))
from prepare_enrollment import metadata_only


class EnrollmentMetadataTests(unittest.TestCase):
    def test_only_native_identity_addition_is_repairable(self):
        self.assertTrue(metadata_only('# Created by Vdsm\n', '  PRODUCT_UUID=example-machine-id: add\n'))
        self.assertTrue(metadata_only('# Created by Vdsm\n', 'HOSTNAME=host.example: add\n'))

    def test_existing_device_entries_prevent_automatic_repair(self):
        self.assertFalse(metadata_only('IDTYPE=sys_wwid IDNAME=disk\n', 'PRODUCT_UUID=example-machine-id: add\n'))

    def test_unknown_or_empty_change_list_is_rejected(self):
        for message in ('', 'PVID=example: update', 'PRODUCT_UUID=example: remove',
                        'PRODUCT_UUID=example: add\nIDNAME=new-device: add'):
            self.assertFalse(metadata_only('# Created by Vdsm\n', message))
