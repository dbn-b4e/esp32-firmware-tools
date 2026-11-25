import base64
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from matter import commissioning as mc  # noqa: E402

# Reference values of the Matter SDK (CHIPDeviceConfig.h test defaults).
SDK_PASSCODE = 20202021
SDK_DISCRIMINATOR = 3840
SDK_SALT_B64 = "U1BBS0UyUCBLZXkgU2FsdA=="
SDK_VERIFIER_B64 = ("uWFwqugDNGiEck/po7KHwwMwwqZgN10XuyBajPGuyzUEV/iree4lOrao5GuwnlQ65CJzbeUB49s31EH+NEkg0JVI5MGCQGMMT/"
                    "SRPFNRODm3wH/MBiehuFc6FJ/NH6Rmzw==")


class SdkVectors(unittest.TestCase):
    def test_qr_payload(self):
        self.assertEqual(mc.qr_payload(SDK_PASSCODE, SDK_DISCRIMINATOR), "MT:Y.K9042C00KA0648G00")

    def test_manual_code(self):
        self.assertEqual(mc.manual_code(SDK_PASSCODE, SDK_DISCRIMINATOR), "34970112332")

    def test_verifier(self):
        verifier = mc.spake2p_verifier(SDK_PASSCODE, base64.b64decode(SDK_SALT_B64), 1000)
        self.assertEqual(base64.b64encode(verifier).decode(), SDK_VERIFIER_B64)


class Identity(unittest.TestCase):
    def test_random_identity_is_consistent(self):
        ident = mc.new_identity()
        self.assertNotIn(ident["passcode"], mc.INVALID_PASSCODES)
        self.assertLess(ident["discriminator"], 0x1000)
        self.assertEqual(len(base64.b64decode(ident["verifier_b64"])), 97)
        self.assertTrue(ident["qr"].startswith("MT:"))
        self.assertEqual(len(ident["manual_code"]), 11)
        self.assertNotEqual(ident["qr"], "MT:Y.K9042C00KA0648G00")

    def test_invalid_values_rejected(self):
        for bad in (0, 12345678, 11111111, 100000000):
            with self.assertRaises(ValueError):
                mc.check_passcode(bad)
        with self.assertRaises(ValueError):
            mc.check_discriminator(4096)

    def test_cli_new_show_and_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, header = Path(tmp) / "id", Path(tmp) / "sketch" / "matter_identity.h"
            self.assertEqual(mc.main(["new", "--out", str(out), "--header", str(header),
                                      "--passcode", "13572468", "--discriminator", "1234"]), 0)
            text = header.read_text()
            self.assertIn("#define MATTER_ID_PASSCODE         13572468u", text)
            self.assertIn("#define MATTER_ID_DISCRIMINATOR    1234u", text)
            self.assertEqual(mc.main(["new", "--out", str(out)]), 2)
            self.assertEqual(mc.main(["show", "--out", str(out)]), 0)



class ProjectIntegration(unittest.TestCase):
    def _project(self, tmp, with_matter=True):
        import json, shutil
        demo = ROOT / "examples" / "c6-zigbee-demo"
        root = Path(tmp) / "proj"
        shutil.copytree(demo, root, ignore=shutil.ignore_patterns("build", "firmware", "info", "build.log"))
        config = json.loads((root / "build-config.json").read_text())
        if with_matter:
            config["paths"]["matter_identity"] = "commissioning"
            config["paths"]["matter_header"] = "sketch/matter_identity.h"
        (root / "build-config.json").write_text(json.dumps(config))
        return root

    def test_new_show_and_prepare_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            self.assertEqual(mc.project_prepare_build(root), 2)          # no identity yet
            self.assertEqual(mc.project_main(root, ["new"]), 0)
            self.assertEqual(mc.project_main(root, ["new"]), 2)          # refuses overwrite
            header = root / "sketch" / "matter_identity.h"
            header.unlink()
            self.assertEqual(mc.project_prepare_build(root), 0)          # header regenerated
            self.assertIn("MATTER_ID_VERIFIER_B64", header.read_text())

    def test_project_without_matter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp, with_matter=False)
            self.assertEqual(mc.project_prepare_build(root), 0)
            self.assertEqual(mc.project_main(root, ["show"]), 2)

    def test_matter_paths_confined_to_project(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            config = json.loads((root / "build-config.json").read_text())
            config["paths"]["matter_identity"] = "../outside"
            (root / "build-config.json").write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                mc.project_prepare_build(root)


class PartitionCsvComments(unittest.TestCase):
    def test_comment_lines_with_commas_are_ignored(self):
        import subprocess
        script = (
            "from arduino import engine; from pathlib import Path; "
            "Path(engine.SKETCH_FOLDER, 'partitions.csv').write_text("
            "'# Name, Type, SubType, Offset, Size\\n# note: 2,6 Mo -> one app, no OTA\\n"
            "nvs, data, nvs, 0x9000, 0xC000\\notadata, data, ota, 0x15000, 0x2000\\n"
            "app0, app, ota_0, 0x20000, 0x3D0000\\n'); "
            "rows = engine.parse_partition_csv(); "
            "assert [r['Name'] for r in rows] == ['nvs', 'otadata', 'app0'], rows; "
            "assert all(r['Offset'] for r in rows)")
        with tempfile.TemporaryDirectory() as tmp:
            import json, shutil, os
            root = Path(tmp) / "proj"
            shutil.copytree(ROOT / "examples" / "c6-zigbee-demo", root,
                            ignore=shutil.ignore_patterns("build", "firmware", "info", "build.log"))
            env = {**os.environ, "ESP32_BUILD_PROJECT": str(root), "PYTHONPATH": str(ROOT)}
            result = subprocess.run([sys.executable, "-c", script], cwd=root / "sketch", env=env,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
