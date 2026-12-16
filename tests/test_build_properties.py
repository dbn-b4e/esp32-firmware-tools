import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_project
from arduino.project import libs_fingerprint, load_config


ROOT = test_project.ROOT
CPP_FLAGS = "compiler.cpp.extra_flags"


class BuildPropertiesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.config = test_project.ProjectTests().fixture(self.root)
        env_patch = patch.dict(os.environ, ESP32_BUILD_CONFIG="build-config.json")
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.env = dict(os.environ, ESP32_BUILD_PROJECT=str(self.root))

    def write_config(self, name="build-config.json"):
        (self.root / name).write_text(json.dumps(self.config))

    def assert_rejected(self, properties, message):
        self.config["build_properties"] = properties
        self.write_config()
        with self.assertRaisesRegex(ValueError, message):
            load_config(self.root)

    def test_requires_an_object(self):
        for properties in (None, [], "flags"):
            with self.subTest(properties=properties):
                self.assert_rejected(properties, r"build_properties.*object")

    def test_rejects_keys_outside_allowlist(self):
        self.assert_rejected(
            {"compiler.objcopy.eep.extra_flags": "-DTEST"}, r"build_properties.*objcopy"
        )

    def test_rejects_engine_keys(self):
        for key in ("upload.maximum_size", "recipe.hooks.prebuild.3.pattern",
                    "recipe.hooks.prebuild.3.pattern.windows",
                    "tools.esp32-arduino-libs.path", "recipe.hooks.prebuild.4.pattern"):
            with self.subTest(key=key):
                self.assert_rejected({key: "-DTEST"}, r"build_properties.*" + key)

    def test_rejects_non_string_values(self):
        self.assert_rejected({CPP_FLAGS: 12288}, r"build_properties.*string")

    def test_rejects_invalid_macro_tokens(self):
        for flags in ('-DTEST="x"', "-DTEST=x;y", "-DTEST=$(x)", "-DTEST=x y",
                      "-DTEST\n", "-DTEST\n-DOTHER", "-DTEST\t-DOTHER", "-DTEST=x\x00",
                      "-D1TEST", "-DTEST=", "-DTEST -O2", ""):
            with self.subTest(flags=flags):
                self.assert_rejected({CPP_FLAGS: flags}, r"build_properties.*-D")

    def test_enforces_value_length_limit(self):
        flags = "-DTEST=" + "a" * 1017
        self.config["build_properties"] = {CPP_FLAGS: flags}
        self.write_config()
        self.assertEqual(load_config(self.root)["build_properties"][CPP_FLAGS], flags)
        self.assert_rejected({CPP_FLAGS: "-DTEST=" + "a" * 1018}, r"build_properties.*1024")

    def test_compile_command_uses_only_selected_profile_properties(self):
        partitions = self.root / "src/node/partitions-profile.csv"
        (self.root / self.config["paths"]["partitions"]).rename(partitions)
        self.config["paths"]["partitions"] = "src/node/partitions-profile.csv"
        libraries = self.root / "pinned-libraries"
        libraries.mkdir()
        (libraries / "libexample.a").write_bytes(b"archive")
        files, sha256 = libs_fingerprint(libraries)
        self.config["arduino_libs"] = {
            "path": str(libraries), "files": files, "sha256": sha256, "bootloader": "core",
        }
        self.write_config()

        self.config["build_properties"] = {
            CPP_FLAGS: "-D_FEATURE -DSOME_MACRO=12288",
            "compiler.c.extra_flags": "-DNUMBER=-1.5e+2",
            "compiler.S.extra_flags": "-DASSEMBLY",
            "compiler.ar.extra_flags": "-DARCHIVE",
            "compiler.c.elf.extra_flags": "-DLINK",
        }
        profile = "build-config.profile.json"
        self.write_config(profile)
        expected = [
            "arduino-cli", "compile", "-b",
            "esp32:esp32:esp32c6:FlashSize=4M,PartitionScheme=custom",
            "--build-property", "upload.maximum_size=1048576",
            "--build-path", str(self.root / "out/cache"), "--export-binaries",
            "--output-dir", str(self.root / "out/images"), "-v", "-e",
            "--build-property",
            f'recipe.hooks.prebuild.3.pattern=/bin/cp -f "{partitions}" "{{build.path}}/partitions.csv"',
            "--build-property",
            f'recipe.hooks.prebuild.3.pattern.windows=cmd /c COPY /y "{partitions}" "{{build.path}}\\partitions.csv"',
            "--build-property", f"tools.esp32-arduino-libs.path={libraries}",
            "--build-property",
            'recipe.hooks.prebuild.4.pattern="{tools.esptool_py.path}/{tools.esptool_py.cmd}" '
            '{recipe.hooks.prebuild.4.pattern_args} "{build.path}/{build.project_name}.bootloader.bin" '
            '"{runtime.tools.{build.chip_variant}-libs.path}/bin/bootloader_{build.boot}_{build.boot_freq}.elf"',
        ]
        configured = [
            "--build-property", "compiler.cpp.extra_flags=-D_FEATURE -DSOME_MACRO=12288",
            "--build-property", "compiler.c.extra_flags=-DNUMBER=-1.5e+2",
            "--build-property", "compiler.S.extra_flags=-DASSEMBLY",
            "--build-property", "compiler.ar.extra_flags=-DARCHIVE",
            "--build-property", "compiler.c.elf.extra_flags=-DLINK",
        ]
        script = """
import json
from unittest.mock import patch
from arduino import engine

with patch.object(engine.subprocess, "Popen", side_effect=FileNotFoundError) as compile_process:
    engine.build_sketch()
    compile_process.assert_called_once()
    args, kwargs = compile_process.call_args
    assert not kwargs.get("shell", False)
    print(json.dumps(args[0]))
"""
        for name, additions in (("build-config.json", []), (profile, configured)):
            with self.subTest(profile=name):
                result = subprocess.run(
                    [sys.executable, "-c", script], cwd=ROOT,
                    env=dict(self.env, ESP32_BUILD_CONFIG=name),
                    capture_output=True, text=True, check=True, timeout=10,
                )
                self.assertEqual(
                    json.loads(result.stdout.splitlines()[-1]),
                    expected + additions + ["node.ino"],
                )

    def test_info_displays_configured_properties(self):
        self.config["build_properties"] = {CPP_FLAGS: "-DSOME_MACRO=12288"}
        self.write_config()
        result = self.run_cli("--info")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("compiler.cpp.extra_flags=-DSOME_MACRO=12288", result.stdout)

    def test_build_refuses_invalid_properties_at_startup(self):
        self.config["build_properties"] = {CPP_FLAGS: "-DTEST=x;y"}
        self.write_config()
        result = self.run_cli("--build")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Build refused: build_properties", result.stderr)
        self.assertFalse((self.root / "out").exists())

    def run_cli(self, option):
        return subprocess.run(
            [sys.executable, str(ROOT / "build.py"), "--project", str(self.root), option],
            env=dict(self.env, PATH=""), capture_output=True, text=True, timeout=10,
        )
