#!/usr/bin/env python3
"""Post-download validation for physionet_bigideas_e4_eda_f32.

Checks that SHA256SUMS.txt is the pinned release list and lists exactly the 16
pinned EDA_<id>.csv hashes, re-hashes every local file, checks the header line
and first data row of each EDA file, rejects stray files, and writes
download_inventory.json.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # keep the recipe directory free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import eda_pins as pins  # noqa: E402

FIRST_ROW_RE = re.compile(rb"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?,-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?\r?")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fail(message: str) -> None:
    raise SystemExit(f"download check failed: {message}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    root = args.download_dir

    sums_path = root / "SHA256SUMS.txt"
    if sums_path.stat().st_size != pins.SHA256SUMS_BYTES or sha256_file(sums_path) != pins.SHA256SUMS_SHA256:
        fail("SHA256SUMS.txt size or hash differs from pin")
    listed: dict[str, str] = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) != 2 or not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            fail(f"malformed SHA256SUMS line {line!r}")
        listed[parts[1]] = parts[0]
    if len(listed) != pins.SHA256SUMS_ENTRIES:
        fail(f"SHA256SUMS lists {len(listed)} entries, expected {pins.SHA256SUMS_ENTRIES}")
    eda_listed = {path for path in listed if re.fullmatch(r"[0-9]{3}/EDA_[0-9]{3}\.csv", path)}
    pinned_paths = {row[1] for row in pins.EDA_FILES}
    if eda_listed != pinned_paths:
        fail(f"SHA256SUMS EDA set differs from pins: {sorted(eda_listed ^ pinned_paths)}")
    if listed.get("LICENSE.txt") != pins.LICENSE_SHA256:
        fail("LICENSE.txt hash in SHA256SUMS differs from pin")

    license_path = root / "LICENSE.txt"
    if license_path.stat().st_size != pins.LICENSE_BYTES or sha256_file(license_path) != pins.LICENSE_SHA256:
        fail("LICENSE.txt size or hash mismatch")

    files = []
    expected_names = set()
    for participant, path, size, sha in pins.EDA_FILES:
        if listed[path] != sha:
            fail(f"{path}: pinned hash differs from SHA256SUMS")
        name = pins.local_name(participant)
        expected_names.add(name)
        local = root / "eda" / name
        if not local.is_file():
            fail(f"missing {local}")
        if local.stat().st_size != size:
            fail(f"{name}: size {local.stat().st_size} != {size}")
        actual = sha256_file(local)
        if actual != sha:
            fail(f"{name}: SHA-256 mismatch")
        with local.open("rb") as fh:
            head = fh.read(4096).split(b"\n")
        if len(head) < 3 or head[0].removesuffix(b"\r") != pins.HEADER:
            fail(f"{name}: header line is not {pins.HEADER!r}: {head[0][:80]!r}")
        if not FIRST_ROW_RE.fullmatch(head[1]):
            fail(f"{name}: first data row is not 'timestamp,value': {head[1][:80]!r}")
        files.append({
            "participant": participant,
            "release_path": path,
            "local_path": f"eda/{name}",
            "size_bytes": size,
            "sha256": actual,
        })

    stray = sorted(p.name for p in (root / "eda").iterdir() if p.name not in expected_names)
    if stray:
        fail(f"stray files in eda/: {stray}")

    inventory = {
        "dataset_id": pins.DATASET_ID,
        "release": pins.RELEASE,
        "sha256sums": {"size_bytes": pins.SHA256SUMS_BYTES, "sha256": pins.SHA256SUMS_SHA256},
        "license_txt": {"size_bytes": pins.LICENSE_BYTES, "sha256": pins.LICENSE_SHA256},
        "license_evidence": {"path": args.evidence.relative_to(root).as_posix(), "sha256": sha256_file(args.evidence)},
        "eda_files": files,
        "eda_total_bytes": sum(row["size_bytes"] for row in files),
    }
    if inventory["eda_total_bytes"] != pins.EDA_TOTAL_BYTES:
        fail(f"EDA total {inventory['eda_total_bytes']} != {pins.EDA_TOTAL_BYTES}")
    (root / "download_inventory.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    print(f"download check ok: {len(files)} EDA files, {inventory['eda_total_bytes']} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
