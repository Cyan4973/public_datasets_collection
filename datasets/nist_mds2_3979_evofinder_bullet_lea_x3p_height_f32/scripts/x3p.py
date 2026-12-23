"""ISO 25178-72 X3P reader and regime check for Evofinder 6.7.1.148 land scans.

Pure standard library. An X3P file is a ZIP holding main.xml,
bindata/data.bin and md5checksum.hex. This module accepts exactly the
regime collected by the recipe and raises SystemExit on any deviation, so a
member from another instrument, version, lateral increment or data type is
rejected rather than mixed in.
"""
from __future__ import annotations

import hashlib
import io
import struct
import sys
import xml.etree.ElementTree as ET
import zipfile
from array import array

if sys.byteorder != "little":  # array('f'/'I') is used for native decoding
    raise SystemExit("FATAL: this recipe assumes a little-endian host")

EXPECTED_MEMBERS = {"main.xml", "bindata/data.bin", "md5checksum.hex"}
EXPECTED = {
    "Revision": "ISO5436 - 2000",
    "FeatureType": "SUR",
    "CX/AxisType": "I", "CX/DataType": "F", "CX/Increment": "3.57142857142857e-006", "CX/Offset": "0",
    "CY/AxisType": "I", "CY/DataType": "F", "CY/Increment": "3.57142857142857e-006", "CY/Offset": "0",
    "CZ/AxisType": "A", "CZ/DataType": "F", "CZ/Increment": "1", "CZ/Offset": "0",
    "Manufacturer": "ScannBI Technology Ltd",
    "Model": "Evofinder",
    "Version": "6.7.1.148",
    "SizeZ": "1",
    "PointDataLink": "bindata/data.bin",
}
CANONICAL_NAN = 0x7FC00000
EXP_MASK = 0x7F800000
MAX_NAN_FRACTION = 0.60
MIN_DISTINCT_FINITE = 10000
# Heights are absolute stage Z coordinates in metres (probes: -0.42 mm to
# -9.3 mm, the offset varies per bullet); |z| >= 0.05 m would be a unit or
# decode error (micrometre-scaled heights would be ~1e2-1e4).
MAX_ABS_HEIGHT_M = 0.05


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def _strip(tag: str) -> str:
    return tag.split("}", 1)[-1]


def parse_main_xml(xml_bytes: bytes) -> dict:
    root = ET.fromstring(xml_bytes)
    flat: dict[str, str] = {}

    def walk(el, path):
        kids = list(el)
        name = _strip(el.tag)
        if not kids:
            flat[path + name] = (el.text or "").strip()
        for k in kids:
            walk(k, path + name + "/")

    walk(root, "")
    out = {}
    for full, val in flat.items():
        parts = full.split("/")
        leaf = parts[-1]
        if len(parts) >= 2 and parts[-2] in ("CX", "CY", "CZ"):
            out[f"{parts[-2]}/{leaf}"] = val
        else:
            out.setdefault(leaf, val)
    return out


def read_x3p(blob: bytes, label: str) -> tuple[dict, bytes]:
    """Return (metadata, data.bin bytes) after all integrity and regime checks."""
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        die(f"{label}: not a ZIP/X3P ({exc})")
    names = set(z.namelist())
    if names != EXPECTED_MEMBERS:
        die(f"{label}: X3P members {sorted(names)} != {sorted(EXPECTED_MEMBERS)}")
    main = z.read("main.xml")
    md5file = z.read("md5checksum.hex").decode("ascii", "replace").split()
    if not md5file or md5file[0].lower() != hashlib.md5(main).hexdigest():
        die(f"{label}: md5checksum.hex does not match main.xml")
    meta = parse_main_xml(main)
    for key, want in EXPECTED.items():
        if meta.get(key) != want:
            die(f"{label}: main.xml {key}={meta.get(key)!r}, expected {want!r}")
    try:
        sx, sy = int(meta["SizeX"]), int(meta["SizeY"])
    except (KeyError, ValueError):
        die(f"{label}: missing SizeX/SizeY")
    if not (100 <= sx <= 10000 and 100 <= sy <= 10000):
        die(f"{label}: implausible matrix {sx}x{sy}")
    data = z.read("bindata/data.bin")
    if len(data) != sx * sy * 4:
        die(f"{label}: data.bin {len(data)} bytes != SizeX*SizeY*4 = {sx * sy * 4}")
    if hashlib.md5(data).hexdigest().upper() != meta.get("MD5ChecksumPointData", "").upper():
        die(f"{label}: data.bin MD5 != MD5ChecksumPointData")
    return {"size_x": sx, "size_y": sy, "serial": meta.get("Serial", ""),
            "date": meta.get("Date", ""), "md5_point_data": meta["MD5ChecksumPointData"].upper()}, data


def height_stats(data: bytes, label: str) -> dict:
    """NaN policy and finite statistics computed from the stored float32 bits."""
    u = array("I")
    u.frombytes(data)
    n = len(u)
    canon = u.count(CANONICAL_NAN)
    nonfinite = 0
    for v in u:
        if (v & EXP_MASK) == EXP_MASK:
            nonfinite += 1
    if nonfinite != canon:
        die(f"{label}: {nonfinite - canon} non-finite values that are not canonical NaN 0x7FC00000")
    f = array("f")
    f.frombytes(data)
    finite_bits = set(u)
    finite_bits.discard(CANONICAL_NAN)
    if not finite_bits:
        die(f"{label}: no finite values")
    vals = [struct.unpack("<f", struct.pack("<I", b))[0] for b in (min(finite_bits, key=_key), max(finite_bits, key=_key))]
    vmin, vmax = vals
    frac = canon / n
    if frac > MAX_NAN_FRACTION:
        die(f"{label}: NaN fraction {frac:.3f} > {MAX_NAN_FRACTION}")
    if len(finite_bits) < MIN_DISTINCT_FINITE:
        die(f"{label}: only {len(finite_bits)} distinct finite values")
    if not (abs(vmin) <= MAX_ABS_HEIGHT_M and abs(vmax) <= MAX_ABS_HEIGHT_M) or vmin >= vmax:
        die(f"{label}: implausible finite range {vmin!r}..{vmax!r}")
    return {"value_count": n, "nan_count": canon, "nan_fraction": round(frac, 6),
            "finite_min": vmin, "finite_max": vmax, "distinct_finite": len(finite_bits)}


def _key(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def validate_x3p(blob: bytes, label: str) -> dict:
    meta, data = read_x3p(blob, label)
    meta.update(height_stats(data, label))
    return meta
