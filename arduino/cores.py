"""Several pinned ESP32 Arduino cores side by side.

arduino-cli keeps one installed version per platform in its data directory. A project that
pins a core version missing from the default data directory gets its own data directory,
~/Library/Arduino15-cores/esp32-<version> (or ~/.arduino15-cores on Linux), selected for every
arduino-cli call through ARDUINO_DIRECTORIES_DATA. The default directory and the projects that
use it are left untouched; user libraries (sketchbook) stay shared.

  build.py --project P core show      # where the pinned core lives
  build.py --project P core install   # download it into its own directory (explicit step)
"""
import os
from pathlib import Path
import platform
import subprocess

ESP32_INDEX = 'https://espressif.github.io/arduino-esp32/package_esp32_index.json'


def default_data_dir():
    home = Path.home()
    return home / 'Library' / 'Arduino15' if platform.system() == 'Darwin' else home / '.arduino15'


def cores_root():
    return default_data_dir().parent / (default_data_dir().name + '-cores')


def _installed(data_dir, core_id, version):
    vendor, arch = core_id.split(':')
    return (Path(data_dir) / 'packages' / vendor / 'hardware' / arch / version).is_dir()


def data_dir_for(config, default_dir=None, root=None):
    """Data directory holding the pinned core: None means the arduino-cli default."""
    core_id, version = config['core']['id'], config['core']['version']
    if _installed(default_dir or default_data_dir(), core_id, version):
        return None
    return Path(root or cores_root()) / f"{core_id.split(':')[1]}-{version}"


def select(config, environ=None, default_dir=None, root=None):
    """Point arduino-cli at the pinned core. An explicit ARDUINO_DIRECTORIES_DATA wins."""
    environ = os.environ if environ is None else environ
    if environ.get('ARDUINO_DIRECTORIES_DATA'):
        return Path(environ['ARDUINO_DIRECTORIES_DATA'])
    target = data_dir_for(config, default_dir, root)
    if target is None:
        return None
    environ['ARDUINO_DIRECTORIES_DATA'] = str(target)
    environ['ARDUINO_DIRECTORIES_DOWNLOADS'] = str(target / 'staging')
    environ['ARDUINO_BOARD_MANAGER_ADDITIONAL_URLS'] = ESP32_INDEX
    return target


def project_main(config, argv, environ=None):
    environ = os.environ if environ is None else environ
    target = select(config, environ)
    spec = f"{config['core']['id']}@{config['core']['version']}"
    where = target or default_data_dir()
    if argv[:1] == ['show']:
        state = 'installé' if _installed(where, config['core']['id'], config['core']['version']) else 'absent'
        print(f"Core {spec} : {where} ({state})")
        return 0
    if argv[:1] == ['install']:
        for cmd in (['arduino-cli', 'core', 'update-index'], ['arduino-cli', 'core', 'install', spec]):
            result = subprocess.run(cmd, env=environ)
            if result.returncode:
                return result.returncode
        print(f"Core {spec} installé dans {where}")
        return 0
    print('Usage : build.py --project P core show|install')
    return 2
