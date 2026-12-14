#!/usr/bin/env python3
"""
Library Requirements Checker for Arduino Projects

Checks the libraries the build uses (sketch libraries/ folder, then arduino-cli user libraries, then core libraries)
against requirements specified in arduino_libraries.txt
"""

import os
from common.console import safe_print as print
from pathlib import Path
import re
import subprocess
from typing import Dict, List, NamedTuple, Tuple, Optional

# Colors for terminal output
COLORS = {
    "green": "\033[92m",
    "red": "\033[91m",
    "yellow": "\033[93m",
    "blue": "\033[94m",
    "bold": "\033[1m",
    "reset": "\033[0m",
}


def print_color(msg: str, color: str = "reset") -> None:
    """Print colored text to terminal."""
    print(f"{COLORS.get(color, '')}{msg}{COLORS['reset']}")


def parse_version(ver_str: str) -> Tuple[int, ...]:
    """
    Parse version string to tuple of integers for comparison.
    Examples: "1.2.3" -> (1, 2, 3), "3.4.9" -> (3, 4, 9)
    """
    try:
        return tuple(int(x) for x in ver_str.split('.'))
    except:
        # Fallback for malformed versions
        return (0,)


class LibraryRequirement:
    """Represents a library requirement with version constraint."""

    def __init__(self, name: str, operator: str, required_version: str):
        self.name = name
        self.operator = operator  # ==, >=, >, <=, <
        self.required_version = required_version

    def check(self, installed_version: Optional[str]) -> Tuple[bool, str]:
        """
        Check if installed version meets requirement.
        Returns: (passes, message)
        """
        if installed_version is None:
            return False, f"❌ {self.name} is NOT installed"

        try:
            installed = parse_version(installed_version)
            required = parse_version(self.required_version)

            if self.operator == "==":
                passes = installed == required
                symbol = "✅" if passes else "❌"
                return passes, f"{symbol} {self.name}: {installed_version} (required: =={self.required_version})"

            elif self.operator == ">=":
                passes = installed >= required
                symbol = "✅" if passes else "❌"
                return passes, f"{symbol} {self.name}: {installed_version} (required: >={self.required_version})"

            elif self.operator == ">":
                passes = installed > required
                symbol = "✅" if passes else "❌"
                return passes, f"{symbol} {self.name}: {installed_version} (required: >{self.required_version})"

            elif self.operator == "<=":
                passes = installed <= required
                symbol = "✅" if passes else "❌"
                return passes, f"{symbol} {self.name}: {installed_version} (required: <={self.required_version})"

            elif self.operator == "<":
                passes = installed < required
                symbol = "✅" if passes else "❌"
                return passes, f"{symbol} {self.name}: {installed_version} (required: <{self.required_version})"

            else:
                return False, f"❌ {self.name}: Unknown operator '{self.operator}'"

        except Exception as e:
            return False, f"❌ {self.name}: Error comparing versions: {e}"

    def __repr__(self):
        return f"LibraryRequirement({self.name} {self.operator} {self.required_version})"


def parse_requirements_file(filepath: str) -> List[LibraryRequirement]:
    """
    Parse arduino_libraries.txt file.
    Format:
      Library Name==1.2.3
      Library Name>=1.0.0
      # Comment lines ignored
    """
    requirements = []

    if not os.path.exists(filepath):
        print_color(f"⚠️  Requirements file not found: {filepath}", "yellow")
        return requirements

    with open(filepath, 'r') as f:
        for line_num, line in enumerate(f, 1):
            line = line.strip()

            # Skip empty lines and comments
            if not line or line.startswith('#'):
                continue

            # Parse requirement: "Library Name==1.2.3" or "Library Name>=1.0.0"
            match = re.match(r'^(.+?)(==|>=|>|<=|<)(.+)$', line)
            if match:
                name = match.group(1).strip()
                operator = match.group(2).strip()
                ver = match.group(3).strip()
                requirements.append(LibraryRequirement(name, operator, ver))
            else:
                print_color(f"⚠️  Line {line_num}: Invalid format: {line}", "yellow")

    return requirements


# ============================================================================
# LIBRARY RESOLUTION (esp32-console spec, section 10.4)
# One resolution - folder and version of each library, as the build uses it - serves the requirements check below and
# the generated libraries.h (libraries_header.py).
# ============================================================================

# Architecture of every board of the esp32:esp32 core, the only core this engine builds with (project.load_config).
ARCH = 'esp32'


class Library(NamedTuple):
    """A library as the build would use it. location: 'sketch' (the sketch's own libraries/ folder, given to
    arduino-cli with --libraries), 'user' (arduino-cli user libraries) or 'core' (bundled with the board package)."""
    version: str
    folder: Path
    location: str

    @property
    def local(self) -> bool:
        return self.location == 'sketch'


def read_properties(folder) -> Optional[Dict[str, str]]:
    """The keys of a library folder's library.properties, None when the folder has none."""
    path = Path(folder) / 'library.properties'
    if not path.is_file():
        return None
    values = {}
    for line in path.read_text(errors='replace').splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key.strip()] = value.strip()
    return values


def user_library_dirs() -> List[Path]:
    """The arduino-cli user libraries (sketchbook), ~/Documents/Arduino/libraries by default."""
    try:
        out = subprocess.check_output(['arduino-cli', 'config', 'get', 'directories.user'], text=True,
                                      stderr=subprocess.DEVNULL).strip()
        if out:
            return [Path(out) / 'libraries']
    except (OSError, subprocess.CalledProcessError):
        pass
    return [Path.home() / 'Documents' / 'Arduino' / 'libraries']


def core_library_dir() -> Optional[Path]:
    """libraries/ of the core selected for the project; None when it cannot be found (no core libraries then)."""
    try:
        from .toolchain import build_properties
        return Path(build_properties()['runtime.platform.path']) / 'libraries'
    except Exception:
        return None


def _library_folders(directory) -> List[Tuple[Path, Dict[str, str]]]:
    """(folder, library.properties keys) of each library of a directory, sorted; nothing when it is absent."""
    try:
        folders = sorted(Path(directory).iterdir())
    except OSError:
        return []
    found = []
    for folder in folders:
        values = read_properties(folder) if folder.is_dir() else None
        if values is not None:
            found.append((folder, values))
    return found


def _architecture_rank(values: Dict[str, str], arch: str) -> int:
    """arduino-cli's first criterion between libraries of the same name: 2 = written for this architecture,
    1 = any architecture ('*' or none declared), 0 = other architectures only. The location comes after it."""
    declared = {a.strip() for a in values.get('architectures', '').split(',') if a.strip()}
    if not declared or '*' in declared:
        return 1
    return 2 if arch in declared else 0


def find_libraries(sketch_dir=None, user_dirs=None, core_dir=None, arch: str = ARCH) -> Dict[str, Library]:
    """
    {name: Library} of the libraries the build would use, by disk scan of library.properties:
    - the sketch's libraries/ folder first (given to arduino-cli with --libraries: it always wins),
    - then the user library folders (user_library_dirs() by default), named by their library.properties name,
    - then the core's libraries (core_library_dir() by default, looked up only then; none when it cannot be found),
      named by their folder as get_core_libraries() always did. A core library replaces a user one of the same name
      only when it is written for the architecture and the user one is not (arduino-cli: architecture first, then
      location).
    In a folder, the first library of a name (sorted folders) wins. Folders without library.properties (legacy layout)
    have no version and are skipped.
    """
    found = {}
    if sketch_dir is not None:
        for folder, values in _library_folders(Path(sketch_dir) / 'libraries'):
            if 'name' in values and values['name'] not in found:
                found[values['name']] = Library(values.get('version', '?'), folder, 'sketch')

    ranks = {}
    for directory in (user_library_dirs() if user_dirs is None else user_dirs):
        for folder, values in _library_folders(directory):
            if 'name' in values and values['name'] not in found:
                found[values['name']] = Library(values.get('version', '?'), folder, 'user')
                ranks[values['name']] = _architecture_rank(values, arch)

    if core_dir is None:
        core_dir = core_library_dir()
    if core_dir is not None:
        for folder, values in _library_folders(core_dir):
            name = folder.name
            if 'version' not in values:
                continue
            if name in found and (found[name].local or ranks[name] >= _architecture_rank(values, arch)):
                continue
            found[name] = Library(values['version'], folder, 'core')
    return found


def get_core_libraries(core_dir=None) -> Dict[str, str]:
    """
    Get ESP32 core libraries (WiFi, Preferences, LittleFS, etc.)
    These are bundled with the board package, not shown in arduino-cli lib list
    Returns: {"Library Folder": "3.3.3", ...}; {} when the core folder cannot be found.
    """
    if core_dir is None:
        core_dir = core_library_dir()
    if core_dir is None:
        return {}
    return {folder.name: values['version'] for folder, values in _library_folders(core_dir) if 'version' in values}


def get_installed_libraries(sketch_dir=None, user_dirs=None, core_dir=None) -> Dict[str, str]:
    """
    Compatibility wrapper of find_libraries(): {"Library Name": "1.2.3", ...}
    (user + core libraries, and the sketch's own libraries/ folder when sketch_dir is given).
    """
    return {name: lib.version for name, lib in find_libraries(sketch_dir, user_dirs, core_dir).items()}


def check_requirements(requirements_file: str, verbose: bool = False, sketch_dir=None, user_dirs=None,
                       core_dir=None) -> Tuple[bool, List[str], List[str]]:
    """
    Check if all requirements are satisfied, against the libraries the build would use (find_libraries(): a library
    of the sketch's own libraries/ folder satisfies or fails a requirement with ITS version).

    Returns:
        (all_satisfied, passed_checks, failed_checks)
    """
    requirements = parse_requirements_file(requirements_file)

    if not requirements:
        print_color("⚠️  No requirements found to check", "yellow")
        return True, [], []

    installed = get_installed_libraries(sketch_dir, user_dirs, core_dir)

    if verbose:
        print_color(f"\n📚 Found {len(installed)} installed libraries", "blue")
        print_color(f"📋 Checking {len(requirements)} requirements\n", "blue")

    passed = []
    failed = []

    for req in requirements:
        installed_version = installed.get(req.name)
        passes, message = req.check(installed_version)

        if passes:
            passed.append(message)
        else:
            failed.append(message)

        if verbose or not passes:
            print_color(message, "green" if passes else "red")

    return len(failed) == 0, passed, failed


def print_install_instructions(failed_requirements: List[str]) -> None:
    """Print installation instructions for failed requirements."""
    print_color("\n" + "="*60, "bold")
    print_color("📦 To fix missing/outdated libraries, run:", "yellow")
    print_color("="*60, "bold")
    print()

    # Parse failed requirements to extract library names
    for msg in failed_requirements:
        # Extract library name from message like "❌ Async TCP: ..."
        match = re.match(r'❌\s+(.+?):', msg)
        if match:
            lib_name = match.group(1).strip()
            # Try to extract required version
            version_match = re.search(r'required: [>=<]+(.+?)\)', msg)
            if version_match:
                req_version = version_match.group(1).strip()
                print(f'  arduino-cli lib install "{lib_name}@{req_version}"')
            else:
                print(f'  arduino-cli lib install "{lib_name}"')

    print()


def main():
    """CLI entry point for standalone usage."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Check Arduino library requirements",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 library_checker.py                    # Check requirements
  python3 library_checker.py --verbose          # Verbose output
  python3 library_checker.py --file libs.txt    # Custom requirements file
"""
    )

    parser.add_argument(
        "--file",
        default="../config/arduino_libraries.txt",
        help="Path to requirements file (default: ../config/arduino_libraries.txt)"
    )

    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose output"
    )

    args = parser.parse_args()

    # Make path relative to script location
    script_dir = os.path.dirname(os.path.abspath(__file__))
    requirements_file = os.path.join(script_dir, args.file)

    print_color("\n" + "="*60, "bold")
    print_color("Arduino Library Requirements Check", "bold")
    print_color("="*60 + "\n", "bold")

    all_ok, passed, failed = check_requirements(requirements_file, verbose=args.verbose)

    if all_ok:
        print_color(f"\n✅ All {len(passed)} library requirements satisfied!", "green")
        return 0
    else:
        print_color(f"\n❌ {len(failed)} requirement(s) NOT satisfied", "red")
        print_install_instructions(failed)
        return 1


if __name__ == "__main__":
    exit(main())
