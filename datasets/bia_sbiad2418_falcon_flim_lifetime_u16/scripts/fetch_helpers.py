#!/usr/bin/env python3
"""Validation helpers for download.sh (pure stdlib; no network I/O).

Subcommands:
  study JSON                         validate BioStudies study identity + license
  filelist JSON SELECTION            validate pinned sizes/attributes of selected TIFFs
  xml XML SIZE SHA256 W H            validate a LAS X properties XML (pinned hash + regime)
  header HEADER8 IFD0                validate the 8-byte TIFF header
  tail HEADER8 TAIL IFD0 SIZE SHA W H validate tail hash and the two-plane IFD layout
  range HEADERS START END TOTAL ETAG validate one HTTP 206 range response
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tiff_layout import validate_layout  # noqa: E402

REGIME = {
    "SystemTypeName": "STELLARIS 8",
    "Software": "LAS X 4.4.0.24861",
    "Magnification": "10",
}
LIFETIME_REGIME = {"FrameRepetitions": "5", "MaximumPhotonCounts": "100"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def read_selection(path: str) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader((line for line in handle if not line.startswith("#")), delimiter="\t"))


def walk_attrs(node, out):
    if isinstance(node, dict):
        if "name" in node and "value" in node:
            out.setdefault(str(node["name"]), []).append(str(node["value"]))
        for value in node.values():
            walk_attrs(value, out)
    elif isinstance(node, list):
        for value in node:
            walk_attrs(value, out)


def cmd_study(path: str) -> None:
    study = json.loads(Path(path).read_text(encoding="utf-8"))
    if study.get("accno") != "S-BIAD2418":
        raise SystemExit(f"unexpected accession {study.get('accno')!r}")
    attrs: dict[str, list[str]] = {}
    walk_attrs(study, attrs)
    if "10.6019/S-BIAD2418" not in attrs.get("DOI", []):
        raise SystemExit(f"DOI missing or changed: {attrs.get('DOI')}")
    if "CC BY 4.0" not in attrs.get("License", []):
        raise SystemExit(f"study license changed: {attrs.get('License')}")
    if not any("Fluorescence Lifetime Imaging" in v for v in attrs.get("Imaging method", [])):
        raise SystemExit("study no longer declares FLIM imaging")
    if not any("Stellaris FALCON" in v for v in attrs.get("Imaging instrument", [])):
        raise SystemExit("study no longer declares the Leica Stellaris FALCON instrument")
    print("study_validation=ok accession=S-BIAD2418 license='CC BY 4.0' doi=10.6019/S-BIAD2418")


def cmd_filelist(path: str, selection: str) -> None:
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    by_path = {item.get("path"): item for item in entries if isinstance(item, dict)}
    raw = [p for p in by_path if str(p).startswith("FLIM/raw/")]
    if len(raw) != 85:
        raise SystemExit(f"expected 85 raw FLIM TIFFs in file_list1.json, found {len(raw)}")
    rows = read_selection(selection)
    for row in rows:
        item = by_path.get("FLIM/raw/" + row["file_name"])
        if item is None:
            raise SystemExit(f"selected file missing from file list: {row['file_name']}")
        if int(item.get("size") or -1) != int(row["file_size"]):
            raise SystemExit(f"size changed for {row['file_name']}: {item.get('size')} != {row['file_size']}")
        attrs = {a.get("name"): a.get("value") for a in item.get("attributes", [])}
        if attrs.get("Type") != "FLIM Image" or attrs.get("ID") != row["leap_id"]:
            raise SystemExit(f"attributes changed for {row['file_name']}: {attrs}")
        if attrs.get("Sample Type (CORE/RESECTION)") != row["sample_type"]:
            raise SystemExit(f"sample type changed for {row['file_name']}")
        if attrs.get("Format (FFPE/FROZEN)") != "FFPE":
            raise SystemExit(f"preparation changed for {row['file_name']}")
    print(f"filelist_validation=ok raw_tiffs={len(raw)} selected={len(rows)}")


def xml_regime(text: str) -> dict[str, str]:
    text = re.sub(r'LUTPNGImage="[^"]*"', "", text)
    found = {}
    for key in list(REGIME) + list(LIFETIME_REGIME):
        match = re.search(r"\b" + key + r'="([^"]*)"', text)
        found[key] = match.group(1) if match else ""
    dims = {}
    for axis in ("X", "Y"):
        match = re.search(r'DimID="' + axis + r'" NumberOfElements="(\d+)"', text)
        dims[axis] = int(match.group(1)) if match else -1
    found["dim_x"], found["dim_y"] = str(dims["X"]), str(dims["Y"])
    found["n_channels"] = (re.search(r"<NumberOfChannels>(\d+)<", text) or [None, ""])[1]
    return found


def cmd_xml(path: str, size: str, sha: str, width: str, height: str) -> None:
    p = Path(path)
    if p.stat().st_size != int(size):
        raise SystemExit(f"properties XML size {p.stat().st_size} != pinned {size}")
    actual = sha256_file(p)
    if actual != sha:
        raise SystemExit(f"properties XML SHA-256 mismatch: {actual} != {sha}")
    found = xml_regime(p.read_bytes().decode("utf-8", "replace"))
    for key, expected in {**REGIME, **LIFETIME_REGIME}.items():
        if found[key] != expected:
            raise SystemExit(f"acquisition regime mismatch {key}={found[key]!r} (expected {expected!r})")
    if found["n_channels"] != "2":
        raise SystemExit("properties XML does not describe a two-channel export")
    # LAS X reports the pre-export field size; ImageJ re-saves can differ by a few pixels.
    if abs(int(found["dim_x"]) - int(width)) > 16 or abs(int(found["dim_y"]) - int(height)) > 16:
        raise SystemExit(f"XML dims {found['dim_x']}x{found['dim_y']} far from TIFF {width}x{height}")
    print(f"xml_validation=ok {p.name} system='STELLARIS 8' lasx=4.4.0.24861 dims={found['dim_x']}x{found['dim_y']}")


def cmd_header(path: str, ifd0: str) -> None:
    data = Path(path).read_bytes()
    if len(data) != 8 or data[:4] != b"II*\x00" or struct.unpack("<I", data[4:8])[0] != int(ifd0):
        raise SystemExit(f"TIFF header mismatch: {data.hex()} (expected IFD0 at {ifd0})")


def cmd_tail(header: str, tail: str, ifd0: str, size: str, sha: str, width: str, height: str) -> None:
    tail_path = Path(tail)
    if tail_path.stat().st_size != int(size) - int(ifd0):
        raise SystemExit("tail length mismatch")
    actual = sha256_file(tail_path)
    if actual != sha:
        raise SystemExit(f"tail SHA-256 mismatch: {actual} != {sha}")
    layout = validate_layout(Path(header).read_bytes(), tail_path.read_bytes(), int(ifd0), int(size))
    if layout["width"] != int(width) or layout["height"] != int(height):
        raise SystemExit(f"layout dims {layout['width']}x{layout['height']} != pinned {width}x{height}")
    print(f"tail_validation=ok {width}x{height} plane1_offset={layout['plane1_offset']} plane_bytes={layout['plane_bytes']}")


def cmd_range(headers: str, start: str, end: str, total: str, etag: str) -> None:
    text = Path(headers).read_text(encoding="iso-8859-1")
    blocks = [b for b in re.split(r"(?=^HTTP/)", text, flags=re.MULTILINE) if b.strip()]
    final = blocks[-1] if blocks else ""
    status = re.search(r"^HTTP/\S+\s+(\d+)", final, flags=re.MULTILINE)
    if not status or status.group(1) != "206":
        raise SystemExit(f"range not honored: status={status.group(1) if status else None}")
    cr = re.search(r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", final, flags=re.IGNORECASE | re.MULTILINE)
    if not cr or tuple(map(int, cr.groups())) != (int(start), int(end), int(total)):
        raise SystemExit(f"unexpected Content-Range {cr.groups() if cr else None}")
    tag = re.search(r'^ETag:\s*"?([^"\r\n]*)"?\s*$', final, flags=re.IGNORECASE | re.MULTILINE)
    if not tag or tag.group(1) != etag:
        raise SystemExit(f"ETag changed: {tag.group(1) if tag else None} != {etag}")


def main(argv: list[str]) -> int:
    commands = {
        "study": cmd_study,
        "filelist": cmd_filelist,
        "xml": cmd_xml,
        "header": cmd_header,
        "tail": cmd_tail,
        "range": cmd_range,
    }
    if len(argv) < 2 or argv[1] not in commands:
        raise SystemExit(__doc__)
    commands[argv[1]](*argv[2:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
