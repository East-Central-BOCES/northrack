import importlib.util
from pathlib import Path
import unittest


path = Path(__file__).parents[1] / 'tools/engine_packages.py'
spec = importlib.util.spec_from_file_location('engine_packages', path)
packages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packages)


class EnginePackageTests(unittest.TestCase):
    nvr = '4.5.6-1.el9.noarch'

    def rows(self):
        names = ['ovirt-engine', 'ovirt-engine-setup', 'ovirt-engine-setup-base',
                 'ovirt-engine-setup-plugin-ovirt-engine', 'ovirt-engine-tools-backup']
        return '\n'.join(f'{name} ovirt-engine-4.5.6-1.el9.src.rpm' for name in names)

    def test_setup_stays_on_requested_source_build(self):
        rows = self.rows() + '\novirt-engine-setup ovirt-engine-4.5.7-1.el9.src.rpm'
        result = packages.select(rows, self.nvr)
        self.assertIn('ovirt-engine-setup-' + self.nvr, result)
        self.assertFalse(any('4.5.7' in item for item in result))

    def test_independently_versioned_projects_are_not_selected(self):
        rows = self.rows() + '\novirt-engine-dwh ovirt-engine-dwh-4.5.10-1.el9.src.rpm'
        self.assertFalse(any('dwh' in item for item in packages.select(rows, self.nvr)))

    def test_missing_requested_setup_fails_closed(self):
        with self.assertRaises(ValueError):
            packages.select('ovirt-engine ovirt-engine-4.5.6-1.el9.src.rpm', self.nvr)

    def test_requires_exact_noarch_build(self):
        for value in ['4.5.6', '4.5.6*', '../4.5.6', '4.5.6-1.el9.x86_64']:
            with self.assertRaises(ValueError):
                packages.source_rpm(value)

    def test_dependency_walk_excludes_other_core_builds(self):
        rows = self.rows() + '\novirt-engine-setup ovirt-engine-4.5.7-1.el9.src.rpm'
        rows += '\novirt-engine-dwh ovirt-engine-dwh-4.5.10-1.el9.src.rpm'
        self.assertEqual(packages.excluded(rows, self.nvr), ['ovirt-engine-setup-4.5.7-1.el9.noarch'])

    def test_source_build_selects_python_library_despite_different_name(self):
        rows = self.rows() + '\npython3-ovirt-engine-lib ovirt-engine-4.5.6-1.el9.src.rpm'
        rows += '\npython3-ovirt-engine-lib ovirt-engine-4.5.7-1.el9.src.rpm'
        self.assertIn('python3-ovirt-engine-lib-' + self.nvr, packages.select(rows, self.nvr))
        self.assertIn('python3-ovirt-engine-lib-4.5.7-1.el9.noarch', packages.excluded(rows, self.nvr))
