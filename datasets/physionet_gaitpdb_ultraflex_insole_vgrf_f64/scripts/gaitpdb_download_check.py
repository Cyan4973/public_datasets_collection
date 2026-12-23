#!/usr/bin/env python3
"""Semantic validation of the gaitpdb 1.0.0 downloads.

Checks the pinned release SHA256SUMS.txt; every walk file and format.txt by
size and SHA-256 against both the recipe pins and SHA256SUMS.txt; that
SHA256SUMS.txt lists exactly the pinned walks plus the known non-walk files;
that format.txt documents the 19-column layout. Then parses every walk file
structurally: ASCII, every row exactly 19 whitespace-separated plain decimal
tokens (no blank interior lines), at least 1,000 rows, and on the first
SUM_CHECK_ROWS rows the published left total (column 18) equals the sum of
columns 2-9 within 0.01 N. Writes download_inventory.json on success.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gaitpdb_pins as P  # noqa: E402
import gaitpdb_synth as S  # noqa: E402

TOKEN_RE = re.compile(r"-?[0-9]+(\.[0-9]+)?")
FORMAT_NEEDLES = (
    "Each line contains 19 columns:",
    "Columns   2-9:   Vertical ground reaction force (VGRF, in Newton) on each of 8",
    "Column     18:   Total force under the left foot",
    "The sampling rate was 100 Hz.",
)
MIN_ROWS = 1000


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


def structural_check(text: str, label: str) -> dict:
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    max_dev = 0.0
    for i, line in enumerate(lines):
        f = line.split()
        if len(f) != P.N_FIELDS:
            raise ValueError(f"{label}: row {i + 1} has {len(f)} fields (ragged)")
        for t in f:
            if not TOKEN_RE.fullmatch(t):
                raise ValueError(f"{label}: row {i + 1} bad token {t!r}")
        if i < P.SUM_CHECK_ROWS:
            dev = abs(sum(float(f[c]) for c in P.LEFT_SENSOR_COLS) - float(f[P.COL_LEFT_TOTAL]))
            if dev > P.SUM_TOLERANCE_N:
                raise ValueError(f"{label}: row {i + 1} column 18 != sum of columns 2-9 (dev {dev})")
            max_dev = max(max_dev, dev)
    if len(lines) < MIN_ROWS:
        raise ValueError(f"{label}: only {len(lines)} rows")
    return {"rows": len(lines), "sum_check_rows": min(len(lines), P.SUM_CHECK_ROWS), "sum_check_max_dev": max_dev}


def self_test() -> None:
    text, _, _ = S.synthetic_walk(seed=3, n=1200)
    st = structural_check(text, "synth")
    assert st["rows"] == 1200 and st["sum_check_max_dev"] < 1e-9, st
    lines = text.split("\r\n")
    bad_cases = {
        "ragged": "\r\n".join(lines[:10] + ["\t".join(lines[10].split("\t")[:18])] + lines[11:]),
        "nan": "\r\n".join(lines[:5] + ["\t".join(lines[5].split("\t")[:3] + ["nan"] + lines[5].split("\t")[4:])] + lines[6:]),
        "exponent": "\r\n".join(lines[:5] + ["\t".join(lines[5].split("\t")[:3] + ["1e3"] + lines[5].split("\t")[4:])] + lines[6:]),
        "sum": "\r\n".join(lines[:7] + ["\t".join(lines[7].split("\t")[:17] + ["99999", lines[7].split("\t")[18]])] + lines[8:]),
        "short": "\r\n".join(lines[:500]),
    }
    for name, bad in bad_cases.items():
        try:
            structural_check(bad, name)
        except ValueError:
            continue
        raise AssertionError(f"download-check self-test: {name} accepted")
    print("download-check self-test ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    args = ap.parse_args()
    d = args.download_dir
    self_test()

    sums_path = d / "SHA256SUMS.txt"
    if not sums_path.is_file() or sums_path.stat().st_size != P.SHA256SUMS_BYTES or sha256(sums_path) != P.SHA256SUMS_SHA256:
        raise SystemExit("SHA256SUMS.txt missing or not the pinned release file")
    sums: dict[str, str] = {}
    for line in sums_path.read_text(encoding="ascii").splitlines():
        digest, name = line.split()
        sums[name] = digest
    pinned_names = {r["file"] for r in P.walk_rows()}
    listed_walks = {n for n in sums if P.WALK_RE.match(n)}
    if listed_walks != pinned_names:
        raise SystemExit("SHA256SUMS.txt walk files differ from the pinned walk list")
    others = set(sums) - listed_walks
    if others != set(P.NOT_FETCHED) | {"format.txt"}:
        raise SystemExit(f"unexpected non-walk files in SHA256SUMS.txt: {sorted(others)}")

    check_file(d / "format.txt", P.FORMAT_BYTES, P.FORMAT_SHA256, sums)
    fmt = (d / "format.txt").read_text(encoding="utf-8", errors="replace")
    for needle in FORMAT_NEEDLES:
        if needle not in fmt:
            raise SystemExit(f"format.txt lacks: {needle}")

    inventory = {"dataset_id": P.DATASET_ID, "release": "gaitpdb 1.0.0", "walks": []}
    total = P.SHA256SUMS_BYTES + P.FORMAT_BYTES
    per_study = {"Ga": 0, "Ju": 0, "Si": 0}
    for row in P.walk_rows():
        path = d / row["file"]
        check_file(path, row["size"], row["sha256"], sums)
        try:
            st = structural_check(path.read_bytes().decode("ascii"), row["file"])
        except (ValueError, UnicodeDecodeError) as exc:
            raise SystemExit(f"semantic check failed: {exc}")
        total += row["size"]
        per_study[row["study"]] += 1
        inventory["walks"].append({"file": row["file"], **st})

    if per_study != P.STUDY_COUNTS:
        raise SystemExit(f"per-study counts {per_study} != {P.STUDY_COUNTS}")
    allowed = pinned_names | {"SHA256SUMS.txt", "format.txt", "download_inventory.json"}
    stray = sorted(p.name for p in d.iterdir() if p.is_file() and p.name not in allowed)
    if stray:
        raise SystemExit(f"stray files in download dir: {stray[:5]}")
    inventory["pinned_bytes"] = total
    inventory["walk_count"] = len(pinned_names)
    inventory["per_study"] = per_study
    inventory["total_rows"] = sum(w["rows"] for w in inventory["walks"])
    (d / "download_inventory.json").write_text(json.dumps(inventory, indent=1) + "\n")
    print(f"download check ok: {len(pinned_names)} walks {per_study}, {inventory['total_rows']} rows, {total} pinned bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
