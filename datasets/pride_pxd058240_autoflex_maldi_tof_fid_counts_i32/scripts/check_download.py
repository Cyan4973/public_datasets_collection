#!/usr/bin/env python3
"""Payload validation for download.sh (stdlib only).

Subcommands:
  metadata <project.json> <files.json> <zips.tsv>
      PRIDE v3 project record must still say CC0 / autoflex / PXD058240 and
      the file list must still report every pinned zip at its pinned size.
  zip <path> <zip_name> <zips.tsv>
      The local zip must have the pinned size, an end-of-central-directory
      record pointing at the pinned central directory (offset, size, entry
      count, SHA-256), the pinned number of */1Ref/fid members, and every
      member must inflate with a matching CRC-32 (zipfile.testzip).
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

FID_RE = re.compile(r"^[^/]+/[^/]+/1/1Ref/fid$")


def load_pins(path: Path) -> dict[str, dict]:
    pins: dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, cd_off, cd_size, entries, cd_sha, fids = line.split("\t")
        pins[name] = {
            "size": int(size),
            "cd_offset": int(cd_off),
            "cd_size": int(cd_size),
            "entries": int(entries),
            "cd_sha256": cd_sha,
            "fids": int(fids),
        }
    return pins


def check_metadata(project_path: Path, files_path: Path, pins_path: Path) -> None:
    pins = load_pins(pins_path)
    project = json.loads(project_path.read_text(encoding="utf-8"))
    if project.get("accession") != "PXD058240":
        raise SystemExit(f"unexpected accession {project.get('accession')!r}")
    license_text = str(project.get("license") or "")
    if "CC0" not in license_text and "Public Domain" not in license_text:
        raise SystemExit(f"project license changed: {license_text!r}")
    instruments = " ".join(str(i.get("name", "")) for i in project.get("instruments") or [])
    if "autoflex" not in instruments.lower():
        raise SystemExit(f"instrument list changed: {instruments!r}")
    files = json.loads(files_path.read_text(encoding="utf-8"))
    if not isinstance(files, list):
        raise SystemExit("files listing is not a JSON list")
    listed = {str(f.get("fileName")): int(f.get("fileSizeBytes") or -1) for f in files}
    for name, pin in pins.items():
        if listed.get(name) != pin["size"]:
            raise SystemExit(f"{name}: listed size {listed.get(name)!r} != pinned {pin['size']}")
    print(f"metadata_ok accession=PXD058240 license={license_text!r} instruments={instruments!r} zips={len(pins)}")


def check_zip(path: Path, name: str, pins_path: Path) -> None:
    pin = load_pins(pins_path)[name]
    size = path.stat().st_size
    if size != pin["size"]:
        raise SystemExit(f"{name}: size {size} != pinned {pin['size']}")
    with path.open("rb") as fh:
        head = fh.read(4)
        if head != b"PK\x03\x04":
            raise SystemExit(f"{name}: not a zip (starts with {head!r})")
        tail_len = min(size, 66000)
        fh.seek(size - tail_len)
        tail = fh.read(tail_len)
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0:
            raise SystemExit(f"{name}: no end-of-central-directory record")
        _, _, _, _, entries, cd_size, cd_off, _ = struct.unpack_from("<4sHHHHIIH", tail, eocd)
        if (cd_off, cd_size, entries) != (pin["cd_offset"], pin["cd_size"], pin["entries"]):
            raise SystemExit(f"{name}: central directory {(cd_off, cd_size, entries)} != pinned")
        fh.seek(cd_off)
        cd = fh.read(cd_size)
    digest = hashlib.sha256(cd).hexdigest()
    if digest != pin["cd_sha256"]:
        raise SystemExit(f"{name}: central directory sha256 {digest} != pinned {pin['cd_sha256']}")
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) != pin["entries"]:
            raise SystemExit(f"{name}: {len(infos)} entries != {pin['entries']}")
        fids = [i for i in infos if FID_RE.match(i.filename)]
        if len(fids) != pin["fids"]:
            raise SystemExit(f"{name}: {len(fids)} fid members != pinned {pin['fids']}")
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"{name}: CRC failure in member {bad!r}")
    print(f"zip_ok name={name} size={size} entries={entries} fids={len(fids)} cd_sha256={digest}")


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "metadata" and len(sys.argv) == 5:
        check_metadata(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    elif len(sys.argv) >= 2 and sys.argv[1] == "zip" and len(sys.argv) == 5:
        check_zip(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
