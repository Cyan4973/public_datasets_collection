#!/usr/bin/env python3
"""Semantic validation of the gaitndd 1.0.0 downloads.

Checks every pinned file by size and SHA-256 against both the recipe pins and
the release SHA256SUMS.txt (itself pinned), that RECORDS lists exactly the
pinned records in order, and that every header declares the expected WFDB
geometry (2 signals, 300 Hz, 90,000 frames, format 212, 12-bit ADC, ADC zero
0, files <record>.let / <record>.rit, descriptions left-foot / right-foot).
Writes download_inventory.json on success.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gaitndd_pins as P  # noqa: E402


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_file(path: Path, size: int, sha: str, sums: dict[str, str]) -> None:
    if not path.is_file():
        raise SystemExit(f"missing download: {path}")
    if path.stat().st_size != size:
        raise SystemExit(f"size mismatch: {path} {path.stat().st_size} != {size}")
    digest = sha256(path)
    if digest != sha:
        raise SystemExit(f"SHA-256 mismatch vs pins: {path}")
    if sums.get(path.name) != digest:
        raise SystemExit(f"SHA-256 mismatch vs release SHA256SUMS.txt: {path.name}")


def check_header(path: Path, record: str) -> dict:
    lines = [ln for ln in path.read_text(encoding="ascii").splitlines() if ln.strip() and not ln.startswith("#")]
    if len(lines) != 3:
        raise SystemExit(f"{path.name}: expected 3 header lines, got {len(lines)}")
    rec_line = lines[0].split()
    if rec_line != [record, "2", str(P.SAMPLING_HZ), str(P.FRAMES)]:
        raise SystemExit(f"{path.name}: unexpected record line {lines[0]!r}")
    signals = {}
    for line, (ext, desc) in zip(lines[1:], P.FEET):
        f = line.split()
        if len(f) != 9:
            raise SystemExit(f"{path.name}: unexpected signal line {line!r}")
        if f[0] != f"{record}.{ext}" or f[1] != "212" or f[3] != "12" or f[4] != "0" or f[7] != "0" or f[8] != desc:
            raise SystemExit(f"{path.name}: unexpected signal spec {line!r}")
        if f[2] not in ("1000", "3000"):
            raise SystemExit(f"{path.name}: unexpected gain {f[2]}")
        signals[ext] = {"gain": int(f[2]), "initial_value": int(f[5]), "checksum": int(f[6])}
    if signals["let"]["gain"] != signals["rit"]["gain"]:
        raise SystemExit(f"{path.name}: left/right gains differ")
    return signals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    args = ap.parse_args()
    d = args.download_dir

    sums_path = d / "SHA256SUMS.txt"
    if not sums_path.is_file() or sums_path.stat().st_size != P.SHA256SUMS_BYTES or sha256(sums_path) != P.SHA256SUMS_SHA256:
        raise SystemExit("SHA256SUMS.txt missing or not the pinned release file")
    sums: dict[str, str] = {}
    for line in sums_path.read_text(encoding="ascii").splitlines():
        digest, name = line.split()
        sums[name] = digest

    check_file(d / "RECORDS", P.RECORDS_BYTES, P.RECORDS_SHA256, sums)
    listed = (d / "RECORDS").read_text(encoding="ascii").split()
    pinned = [r["record"] for r in P.record_rows()]
    if listed != pinned:
        raise SystemExit("RECORDS does not list exactly the pinned records in order")

    inventory = {"dataset_id": "physionet_gaitndd_fsr_foot_force_i16", "release": "gaitndd 1.0.0", "records": []}
    total = P.SHA256SUMS_BYTES + P.RECORDS_BYTES
    for row in P.record_rows():
        rec = row["record"]
        check_file(d / f"{rec}.hea", row["hea_bytes"], row["hea_sha256"], sums)
        signals = check_header(d / f"{rec}.hea", rec)
        for ext, _ in P.FEET:
            check_file(d / f"{rec}.{ext}", P.SIGNAL_BYTES, row[f"{ext}_sha256"], sums)
        total += row["hea_bytes"] + 2 * P.SIGNAL_BYTES
        inventory["records"].append({"record": rec, "gain": signals["let"]["gain"]})

    stray = sorted(
        p.name for p in d.iterdir()
        if p.is_file() and p.name not in {"SHA256SUMS.txt", "RECORDS", "download_inventory.json"}
        and not any(p.name == f"{r}.{e}" for r in pinned for e in ("hea", "let", "rit"))
    )
    if stray:
        raise SystemExit(f"stray files in download dir: {stray[:5]}")
    inventory["pinned_bytes"] = total
    inventory["record_count"] = len(pinned)
    inventory["signal_file_count"] = 2 * len(pinned)
    (d / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n")
    print(f"download check ok: {len(pinned)} records, {2 * len(pinned)} signal files, {total} pinned bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
