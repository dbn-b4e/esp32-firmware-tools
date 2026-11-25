#!/usr/bin/env python3
"""Matter commissioning identity for test devices (no certification involved).

Generates the values a Matter device needs to be commissioned with *its own*
code instead of the SDK test code 20202021 / 3840:

  * setup passcode (27 bits) and discriminator (12 bits);
  * SPAKE2+ salt, iteration count and verifier (what the device actually stores);
  * onboarding payload: QR string ``MT:...`` and 11-digit manual pairing code;
  * a C header for the firmware and, if ``qrcode`` is installed, a PNG of the QR.

The device side (ESP32, CHIP ``LegacyTemporaryCommissionableDataProvider``)
reads NVS namespace ``chip-factory``: ``pin-code`` (u32), ``discriminator``
(u32), ``iteration-count`` (u32), ``salt`` and ``verifier`` (base64 strings).

Vendor/Product IDs stay the CSA test ones (0xFFF1 / 0x8000) because the
pre-built Arduino core only carries the example (test) attestation certificate.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import sys
from pathlib import Path

TEST_VENDOR_ID = 0xFFF1
TEST_PRODUCT_ID = 0x8000
DEFAULT_ITERATIONS = 1000
RENDEZVOUS = {"softap": 1, "ble": 2, "onnetwork": 4}

# Passcodes forbidden by the Matter specification (5.1.7.1).
INVALID_PASSCODES = {0, 11111111, 22222222, 33333333, 44444444, 55555555,
                     66666666, 77777777, 88888888, 99999999, 12345678, 87654321}

_BASE38 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-."
# NIST P-256 group order.
_P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


# --------------------------------------------------------------------------- checks
def check_passcode(passcode: int) -> int:
    if not 1 <= passcode <= 99999998 or passcode in INVALID_PASSCODES:
        raise ValueError(f"invalid Matter passcode: {passcode}")
    return passcode


def check_discriminator(discriminator: int) -> int:
    if not 0 <= discriminator <= 0xFFF:
        raise ValueError(f"discriminator must fit in 12 bits: {discriminator}")
    return discriminator


def random_passcode() -> int:
    while True:
        value = secrets.randbelow(99999998) + 1
        if value not in INVALID_PASSCODES:
            return value


# --------------------------------------------------------------------------- SPAKE2+
def spake2p_verifier(passcode: int, salt: bytes, iterations: int) -> bytes:
    """Serialized verifier W0 || L (32 + 65 bytes), as CHIP stores it."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization

    if not 16 <= len(salt) <= 32:
        raise ValueError("SPAKE2+ salt must be 16..32 bytes")
    if not 1000 <= iterations <= 100000:
        raise ValueError("SPAKE2+ iteration count must be 1000..100000")
    ws = hashlib.pbkdf2_hmac("sha256", check_passcode(passcode).to_bytes(4, "little"),
                             salt, iterations, dklen=80)
    w0 = int.from_bytes(ws[:40], "big") % _P256_N
    w1 = int.from_bytes(ws[40:], "big") % _P256_N
    point_l = ec.derive_private_key(w1, ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return w0.to_bytes(32, "big") + point_l


# --------------------------------------------------------------------------- payloads
def _base38(data: bytes) -> str:
    out = []
    for i in range(0, len(data), 3):
        chunk = data[i:i + 3]
        value = int.from_bytes(chunk, "little")
        for _ in range({1: 2, 2: 4, 3: 5}[len(chunk)]):
            out.append(_BASE38[value % 38])
            value //= 38
    return "".join(out)


def qr_payload(passcode: int, discriminator: int, vendor_id: int = TEST_VENDOR_ID,
               product_id: int = TEST_PRODUCT_ID, flow: int = 0, rendezvous: int = 2) -> str:
    """Matter QR string (``MT:`` + base38 of the 88-bit packed payload)."""
    fields = [(0, 3), (vendor_id, 16), (product_id, 16), (flow, 2), (rendezvous, 8),
              (check_discriminator(discriminator), 12), (check_passcode(passcode), 27), (0, 4)]
    value, shift = 0, 0
    for field, width in fields:
        value |= (field & ((1 << width) - 1)) << shift
        shift += width
    return "MT:" + _base38(value.to_bytes(shift // 8, "little"))


_VERHOEFF_D = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
               [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
               [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
               [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
               [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]]
_VERHOEFF_P = [[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
               [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
               [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
               [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8]]
_VERHOEFF_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def _verhoeff(digits: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(i + 1) % 8][int(ch)]]
    return str(_VERHOEFF_INV[c])


def manual_code(passcode: int, discriminator: int) -> str:
    """11-digit manual pairing code (short discriminator, no VID/PID)."""
    short = check_discriminator(discriminator) >> 8
    passcode = check_passcode(passcode)
    code = (f"{(short >> 2) & 0x3}"
            f"{((short & 0x3) << 14) | (passcode & 0x3FFF):05d}"
            f"{passcode >> 14:04d}")
    return code + _verhoeff(code)


def pretty_manual(code: str) -> str:
    return f"{code[:4]}-{code[4:7]}-{code[7:]}"


# --------------------------------------------------------------------------- identity
def new_identity(passcode: int | None = None, discriminator: int | None = None,
                 iterations: int = DEFAULT_ITERATIONS, vendor_id: int = TEST_VENDOR_ID,
                 product_id: int = TEST_PRODUCT_ID, rendezvous: str = "ble") -> dict:
    passcode = check_passcode(passcode) if passcode is not None else random_passcode()
    discriminator = (check_discriminator(discriminator) if discriminator is not None
                     else secrets.randbelow(0x1000))
    salt = secrets.token_bytes(32)
    identity = {
        "vendor_id": vendor_id, "product_id": product_id,
        "passcode": passcode, "discriminator": discriminator,
        "iterations": iterations, "rendezvous": rendezvous,
        "salt_b64": base64.b64encode(salt).decode(),
    }
    return complete(identity)


def complete(identity: dict) -> dict:
    """(Re)compute verifier and onboarding codes from the stored inputs."""
    salt = base64.b64decode(identity["salt_b64"])
    identity["verifier_b64"] = base64.b64encode(
        spake2p_verifier(identity["passcode"], salt, identity["iterations"])).decode()
    identity["qr"] = qr_payload(identity["passcode"], identity["discriminator"],
                                identity["vendor_id"], identity["product_id"],
                                rendezvous=RENDEZVOUS[identity["rendezvous"]])
    identity["manual_code"] = manual_code(identity["passcode"], identity["discriminator"])
    return identity


def c_header(identity: dict) -> str:
    return f"""// Generated by esp32-firmware-tools/matter/commissioning.py -- do not edit, do not commit.
#pragma once
#include <stdint.h>
#define MATTER_ID_VENDOR_ID        0x{identity['vendor_id']:04X}u
#define MATTER_ID_PRODUCT_ID       0x{identity['product_id']:04X}u
#define MATTER_ID_PASSCODE         {identity['passcode']}u
#define MATTER_ID_DISCRIMINATOR    {identity['discriminator']}u
#define MATTER_ID_ITERATIONS       {identity['iterations']}u
#define MATTER_ID_SALT_B64         "{identity['salt_b64']}"
#define MATTER_ID_VERIFIER_B64     "{identity['verifier_b64']}"
#define MATTER_ID_QR               "{identity['qr']}"
#define MATTER_ID_MANUAL_CODE      "{identity['manual_code']}"
"""


def write_outputs(identity: dict, out_dir: Path, header: Path | None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = [out_dir / "matter-identity.json"]
    written[0].write_text(json.dumps(identity, indent=2) + "\n")
    if header is not None:
        header.parent.mkdir(parents=True, exist_ok=True)
        header.write_text(c_header(identity))
        written.append(header)
    try:
        import qrcode
    except ImportError:
        pass
    else:
        png = out_dir / "matter-qr.png"
        qrcode.make(identity["qr"]).save(png)
        written.append(png)
    return written


def describe(identity: dict) -> str:
    lines = [f"QR payload      : {identity['qr']}",
             f"Manual code     : {pretty_manual(identity['manual_code'])}",
             f"Discriminator   : {identity['discriminator']} (0x{identity['discriminator']:03X})",
             f"VID / PID       : 0x{identity['vendor_id']:04X} / 0x{identity['product_id']:04X} (CSA test IDs)"]
    try:
        import qrcode
    except ImportError:
        return "\n".join(lines)
    qr = qrcode.QRCode(border=1)
    qr.add_data(identity["qr"])
    qr.make()
    rows = qr.get_matrix()
    art = []
    for y in range(0, len(rows), 2):
        top, bottom = rows[y], rows[y + 1] if y + 1 < len(rows) else [False] * len(rows[y])
        art.append("".join("█" if t and b else "▀" if t else "▄" if b else " "
                           for t, b in zip(top, bottom)))
    return "\n".join(lines + [""] + art)


# --------------------------------------------------------------------------- project integration
# build-config.json, optional:  "paths": { "matter_identity": "commissioning",
#                                          "matter_header": "sketch/matter_identity.h" }
# Both are confined to the project by arduino.project.load_config like every path.
def _project_paths(root: Path) -> tuple[Path, Path] | None:
    from arduino.project import load_config, project_path
    paths = load_config(root)["paths"]
    if "matter_identity" not in paths and "matter_header" not in paths:
        return None
    if "matter_identity" not in paths or "matter_header" not in paths:
        raise ValueError("paths.matter_identity and paths.matter_header go together")
    return project_path(root, paths["matter_identity"]), project_path(root, paths["matter_header"])


def project_main(root: Path, argv: list[str]) -> int:
    """``build.py --project P matter new|show [--force]``."""
    parser = argparse.ArgumentParser(prog="build.py --project P matter")
    parser.add_argument("cmd", choices=["new", "show"])
    parser.add_argument("--force", action="store_true", help="new: replace the existing identity")
    args = parser.parse_args(argv)
    try:
        paths = _project_paths(root)
    except (ValueError, OSError, KeyError) as exc:
        print(f"Matter refused: {exc}", file=sys.stderr)
        return 2
    if paths is None:
        print("Matter refused: build-config.json has no paths.matter_identity / paths.matter_header",
              file=sys.stderr)
        return 2
    out, header = paths
    extra = ["--force"] if args.force and args.cmd == "new" else []
    return main([args.cmd, "--out", str(out), "--header", str(header), *extra])


def project_prepare_build(root: Path) -> int:
    """Before --build: rewrite the header from the identity JSON. 0 = OK or no Matter."""
    paths = _project_paths(root)
    if paths is None:
        return 0
    out, header = paths
    path = out / "matter-identity.json"
    if not path.exists():
        print("Build refused: no Matter identity, run `build.py matter new` first.", file=sys.stderr)
        return 2
    identity = complete(json.loads(path.read_text()))
    header.parent.mkdir(parents=True, exist_ok=True)
    header.write_text(c_header(identity))
    print(f"Matter : code {pretty_manual(identity['manual_code'])}, QR {identity['qr']}")
    return 0


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    new = sub.add_parser("new", help="generate a new identity (random unless given)")
    new.add_argument("--out", type=Path, required=True, help="directory for JSON/PNG")
    new.add_argument("--header", type=Path, help="C header to write for the firmware")
    new.add_argument("--passcode", type=int)
    new.add_argument("--discriminator", type=int)
    new.add_argument("--force", action="store_true", help="overwrite an existing identity")
    show = sub.add_parser("show", help="print QR and codes of an existing identity")
    show.add_argument("--out", type=Path, required=True)
    show.add_argument("--header", type=Path, help="also (re)write the C header")
    args = parser.parse_args(argv)

    path = args.out / "matter-identity.json"
    if args.cmd == "new":
        if path.exists() and not args.force:
            print(f"{path} exists: use --force to replace it (devices already "
                  f"flashed keep the old code until reflashed).", file=sys.stderr)
            return 2
        identity = new_identity(args.passcode, args.discriminator)
        for written in write_outputs(identity, args.out, args.header):
            print(f"written: {written}")
    else:
        if not path.exists():
            print(f"{path} missing: run 'new' first.", file=sys.stderr)
            return 2
        identity = complete(json.loads(path.read_text()))
        if args.header is not None:
            write_outputs(identity, args.out, args.header)
    print(describe(identity))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
