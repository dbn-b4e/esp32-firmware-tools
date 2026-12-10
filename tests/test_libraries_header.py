"""Generated headers of the boot banner (esp32-console spec, section 10): libraries.h and the build stamp."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def library(folder, name, version):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'library.properties').write_text(f'name={name}\nversion={version}\nauthor=Test\n')
    return folder


class LibrariesHeaderTests(unittest.TestCase):
    def api(self):
        from arduino import libraries_header
        return libraries_header

    def fixture(self, root):
        sketch = root / 'sketch'
        user = root / 'user' / 'libraries'
        library(user / 'ESP_Async_WebServer', 'ESP Async WebServer', '3.9.3')
        library(user / 'Async_TCP', 'Async TCP', '3.4.9')
        library(user / 'PubSubClient', 'PubSubClient', '2.8')
        library(user / 'Quoted', 'Quote "and" back\\slash', '1.0.0')
        library(sketch / 'libraries' / 'Zigbee', 'Zigbee', '4.0.0')
        (root / 'reqs.txt').write_text('# comment\nPubSubClient==2.8\nESP Async WebServer>=3.9.0\nAsync TCP==3.4.9\n\n'
                                       'Quote "and" back\\slash==1.0.0\n')
        return sketch, user

    def test_installed_version_order_escaping_and_no_date(self):
        lh = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user = self.fixture(root)
            libs = lh.resolve(root / 'reqs.txt', sketch, [user])
            text = lh.header(libs)
            self.assertIn('#define EXTERNAL_LIBS_COUNT 5', text)
            self.assertIn('static const char* const EXTERNAL_LIBS_NAMES[]', text)
            self.assertIn('"ESP Async WebServer"', text)
            self.assertIn('"3.9.3"', text)                    # >=: the version found, not the minimum
            self.assertNotIn('3.9.0', text)
            self.assertIn('"Quote \\"and\\" back\\\\slash"', text)
            names = [n for n, _ in libs]
            self.assertEqual(names, sorted(names, key=str.lower))
            self.assertNotRegex(text, r'20\d\d-\d\d-\d\d')       # no date: changes only with the list
            self.assertEqual(text, lh.header(lh.resolve(root / 'reqs.txt', sketch, [user])))

    def test_local_library_first_with_git_sha_and_dirty(self):
        lh = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user = self.fixture(root)
            library(user / 'Zigbee', 'Zigbee', '3.3.4')        # the sketch's copy must win
            local = library(sketch / 'libraries' / 'esp32-console', 'esp32-console', '0.1.0')
            subprocess.run(['git', 'init', '-q', str(local)], check=True)
            subprocess.run(['git', '-C', str(local), '-c', 'user.name=t', '-c', 'user.email=t@t', 'add', '-A'], check=True)
            subprocess.run(['git', '-C', str(local), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x'],
                           check=True)
            sha = subprocess.check_output(['git', '-C', str(local), 'rev-parse', '--short=7', 'HEAD'], text=True).strip()
            libs = dict(lh.resolve(root / 'reqs.txt', sketch, [user], patched={'Zigbee'}))
            self.assertEqual(libs['Zigbee'], '4.0.0 (local, patched)')
            self.assertEqual(libs['esp32-console'], f'0.1.0 ({sha})')
            (local / 'new.txt').write_text('x')
            libs = dict(lh.resolve(root / 'reqs.txt', sketch, [user]))
            self.assertEqual(libs['esp32-console'], f'0.1.0 ({sha}+dirty)')

    def test_missing_library_named(self):
        lh = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            sketch, user = self.fixture(root)
            (root / 'reqs.txt').write_text('Not Installed==1.0.0\n')
            with self.assertRaisesRegex(ValueError, 'Not Installed'):
                lh.resolve(root / 'reqs.txt', sketch, [user])

    def test_write_only_when_changed_and_check(self):
        lh = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            out = root / 'libraries.h'
            self.assertTrue(lh.write_if_changed(out, 'A\n'))
            first = out.stat().st_mtime_ns
            self.assertFalse(lh.write_if_changed(out, 'A\n'))
            self.assertEqual(out.stat().st_mtime_ns, first)
            self.assertTrue(lh.matches(out, 'A\n'))
            self.assertFalse(lh.matches(out, 'B\n'))
            self.assertFalse(lh.matches(root / 'absent.h', 'A\n'))

    def test_build_stamp(self):
        lh = self.api()
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as t:
            root = Path(t)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            (root / 'f.txt').write_text('x')
            subprocess.run(['git', '-C', str(root), 'add', '-A'], check=True)
            subprocess.run(['git', '-C', str(root), '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'x'],
                           check=True)
            sha = subprocess.check_output(['git', '-C', str(root), 'rev-parse', '--short=7', 'HEAD'], text=True).strip()
            text = lh.build_stamp(root, now='2026-12-10 11:06')
            self.assertIn(f'#define B4E_BUILD_STAMP "2026-12-10 11:06 {sha}"', text)
            (root / 'f.txt').write_text('y')
            self.assertIn(f'{sha}+dirty"', lh.build_stamp(root, now='2026-12-10 11:06'))
            self.assertIn('#define OTHER "2026-12-10 11:06 ', lh.build_stamp(root, now='2026-12-10 11:06', macro='OTHER'))


if __name__ == '__main__':
    unittest.main()
