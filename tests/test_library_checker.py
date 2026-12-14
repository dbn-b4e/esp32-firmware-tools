"""One library resolution for the requirements check and libraries.h (esp32-console spec, section 10.4)."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def library(folder, name, version, architectures=None):
    folder.mkdir(parents=True, exist_ok=True)
    text = f'name={name}\nversion={version}\nauthor=Test\n'
    if architectures is not None:
        text += f'architectures={architectures}\n'
    (folder / 'library.properties').write_text(text)
    return folder


class LibraryResolutionTests(unittest.TestCase):
    def api(self):
        from arduino import library_checker
        return library_checker

    def fixture(self, root):
        """A sketch with its own Zigbee 4.0.0, a user folder with Zigbee 3.3.4 and PubSubClient, a core folder."""
        sketch = root / 'sketch'
        user = root / 'user' / 'libraries'
        core = root / 'core' / 'libraries'
        library(sketch / 'libraries' / 'Zigbee', 'Zigbee', '4.0.0', 'esp32')
        library(user / 'Zigbee', 'Zigbee', '3.3.4', 'esp32')
        library(user / 'PubSubClient', 'PubSubClient', '2.8', '*')
        library(core / 'Network', 'Networking', '3.3.4', 'esp32')     # core libraries are named by their folder
        library(core / 'Preferences', 'Preferences', '3.3.4', 'esp32')
        (user / 'Legacy').mkdir(parents=True)                         # no library.properties: no version to check
        (user / 'Legacy' / 'Legacy.h').write_text('')
        return sketch, user, core

    def check(self, root, lines, sketch, user, core):
        (root / 'reqs.txt').write_text(lines)
        with contextlib.redirect_stdout(io.StringIO()):
            return self.api().check_requirements(str(root / 'reqs.txt'), sketch_dir=sketch, user_dirs=[user],
                                                 core_dir=core)

    def test_find_libraries_priority_folder_and_location(self):
        lc = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            found = lc.find_libraries(sketch, [user], core)
            self.assertEqual(found['Zigbee'].version, '4.0.0')
            self.assertEqual(found['Zigbee'].folder, sketch / 'libraries' / 'Zigbee')
            self.assertTrue(found['Zigbee'].local)
            self.assertEqual(found['PubSubClient'].version, '2.8')
            self.assertFalse(found['PubSubClient'].local)
            self.assertEqual(found['PubSubClient'].location, 'user')
            self.assertEqual(found['Network'].version, '3.3.4')
            self.assertEqual(found['Network'].location, 'core')
            self.assertNotIn('Legacy', found)
            self.assertEqual(lc.find_libraries(None, [user], core)['Zigbee'].version, '3.3.4')

    def test_sketch_local_library_satisfies_with_its_own_version(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            ok, passed, failed = self.check(root, 'Zigbee==4.0.0\n', sketch, user, core)
            self.assertTrue(ok, failed)
            self.assertEqual(passed, ['✅ Zigbee: 4.0.0 (required: ==4.0.0)'])

    def test_sketch_local_library_with_wrong_version_fails(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            ok, passed, failed = self.check(root, 'Zigbee==3.3.4\n', sketch, user, core)   # the user copy would match
            self.assertFalse(ok)
            self.assertEqual(failed, ['❌ Zigbee: 4.0.0 (required: ==3.3.4)'])

    def test_core_libraries_found(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            ok, passed, failed = self.check(root, 'Network==3.3.4\nPreferences>=3.0.0\n', sketch, user, core)
            self.assertTrue(ok, failed)
            self.assertEqual(passed, ['✅ Network: 3.3.4 (required: ==3.3.4)',
                                      '✅ Preferences: 3.3.4 (required: >=3.0.0)'])

    def test_missing_library_still_fails(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            ok, passed, failed = self.check(root, 'PubSubClient==2.8\nNot Installed==1.0.0\nLegacy>=1.0\n',
                                            sketch, user, core)
            self.assertFalse(ok)
            self.assertEqual(passed, ['✅ PubSubClient: 2.8 (required: ==2.8)'])
            self.assertEqual(failed, ['❌ Not Installed is NOT installed', '❌ Legacy is NOT installed'])

    def test_header_and_check_report_the_same_version(self):
        from arduino import libraries_header
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            ok, passed, failed = self.check(root, 'Zigbee>=1.0\nPubSubClient>=1.0\nNetwork>=1.0\n', sketch, user, core)
            self.assertTrue(ok, failed)
            checked = dict(message[2:].split(' (required')[0].split(': ') for message in passed)
            header = dict(libraries_header.resolve(root / 'reqs.txt', sketch, [user], patched={'Zigbee'}, core_dir=core))
            self.assertEqual(header['Zigbee'], '4.0.0 (local, patched)')
            self.assertEqual(header['Network'], '3.3.4')
            self.assertEqual({name: text.split(' ')[0] for name, text in header.items()}, checked)
            self.assertEqual(checked, {'Zigbee': '4.0.0', 'PubSubClient': '2.8', 'Network': '3.3.4'})

    def test_same_name_in_user_and_core_follows_the_architecture_then_the_location(self):
        """arduino-cli prefers a library written for the architecture, then the user folder over the core."""
        lc = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            user = root / 'user'
            core = root / 'core'
            library(user / 'SD', 'SD', '1.2.4', '*')                  # any architecture: the core's SD compiles
            library(core / 'SD', 'SD', '3.3.4', 'esp32')
            library(user / 'Matter', 'Matter', '9.0.0', 'esp32')      # written for esp32: the user copy compiles
            library(core / 'Matter', 'Matter', '3.3.4', 'esp32')
            library(user / 'Ticker', 'Ticker', '5.0.0', '*')          # both for any architecture: the user copy
            library(core / 'Ticker', 'Ticker', '3.3.4', '*')
            found = lc.find_libraries(None, [user], core)
            self.assertEqual((found['SD'].version, found['SD'].location), ('3.3.4', 'core'))
            self.assertEqual((found['Matter'].version, found['Matter'].location), ('9.0.0', 'user'))
            self.assertEqual((found['Ticker'].version, found['Ticker'].location), ('5.0.0', 'user'))

    def test_compatibility_wrappers(self):
        lc = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            self.assertEqual(lc.get_core_libraries(core), {'Network': '3.3.4', 'Preferences': '3.3.4'})
            self.assertEqual(lc.get_installed_libraries(user_dirs=[user], core_dir=core),
                             {'Zigbee': '3.3.4', 'PubSubClient': '2.8', 'Network': '3.3.4', 'Preferences': '3.3.4'})

    def test_core_folder_not_found_means_no_core_libraries(self):
        lc = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user, core = self.fixture(root)
            with mock.patch('arduino.toolchain.build_properties', side_effect=ValueError('no project')):
                self.assertIsNone(lc.core_library_dir())
                found = lc.find_libraries(sketch, [user])
            self.assertEqual(sorted(found), ['PubSubClient', 'Zigbee'])
            self.assertEqual(lc.find_libraries(sketch, [user], root / 'absent'), found)


if __name__ == '__main__':
    unittest.main()
