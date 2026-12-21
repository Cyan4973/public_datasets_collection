#!/usr/bin/env python3
"""Independently re-derive and check the Cremona a6 / a4 int64 samples.

Re-parses every source table with a strict regular expression (a different
code path from the builder), re-applies the same overflow policy (drop the
row from both series when a4 or a6 is outside [-2^63, 2^63)), and compares
the expected little-endian int64 bytes with every sample file. Also checks
the sample index, stored-dtype min/max, the build stats, the manifest's
sample counts, byte totals and declared overflow-drop counts, and rejects
constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "cremona_ecdata_elliptic_curve_weierstrass_coeff_i64"
SERIES = {"a6_i64": 8, "a4_i64": 7}  # regex group of the coefficient
LINE_RE = re.compile(
    r"^([0-9]+) ([a-z]+) ([0-9]+) \[(-?[0-9]+),(-?[0-9]+),(-?[0-9]+),(-?[0-9]+),(-?[0-9]+)\] ([0-9]+) ([0-9]+)\n$"
)
LO, HI = -(2**63), 2**63


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recipe-dir", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    data_root = args.data_root

    manifest = tomllib.loads((args.recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    resources = []
    for line in (args.recipe_dir / "resources.tsv").read_text(encoding="ascii").splitlines():
        if line and not line.startswith("#"):
            f = line.split("\t")
            resources.append((f[0], int(f[1]), int(f[2]), int(f[3]), f[4], f[5]))
    if len(resources) != 50 or resources[0][1] != 0 or resources[-1][2] != 499999:
        fail("resources.tsv must list 50 files spanning conductors 0..499999")
    for (_, _, prev_hi, _, _, _), (_, lo, _, _, _, _) in zip(resources, resources[1:]):
        if lo != prev_hi + 1:
            fail("conductor ranges in resources.tsv are not contiguous")

    validation = json.loads((args.download_dir.parent / "validation.json").read_text(encoding="utf-8"))
    validated = {entry["file"]: entry for entry in validation["files"]}

    index_rows = [
        json.loads(line)
        for line in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    index = {(row["series_id"], row["source_file"]): row for row in index_rows}
    if len(index) != len(index_rows) or len(index_rows) != 2 * len(resources):
        fail(f"index has {len(index_rows)} rows, expected {2 * len(resources)} unique rows")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text(encoding="utf-8"))
    stats_by_file = {entry["file"]: entry for entry in stats["files"]}

    totals = {sid: [0, 0] for sid in SERIES}  # samples, bytes
    wide = {sid: [0, 0] for sid in SERIES}  # values outside int32, values
    dropped_total = 0
    rows_total = 0
    for name, n0, n1, size, blob, pinned_sha256 in resources:
        path = args.download_dir / name
        raw = path.read_bytes()
        if len(raw) != size or hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() != blob:
            fail(f"{name}: source size or git blob sha1 differs from pin")
        if hashlib.sha256(raw).hexdigest() != pinned_sha256:
            fail(f"{name}: sha256 differs from pinned resources.tsv value")
        if validated.get(name, {}).get("sha256") != pinned_sha256:
            fail(f"{name}: sha256 differs from download validation record")
        expected = {sid: [] for sid in SERIES}
        dropped = 0
        rows = 0
        with path.open("r", encoding="ascii", newline="") as fh:
            for lineno, line in enumerate(fh, 1):
                m = LINE_RE.match(line)
                if not m:
                    fail(f"{name}:{lineno}: malformed row")
                conductor = int(m.group(1))
                if conductor < n0 or conductor > n1:
                    fail(f"{name}:{lineno}: conductor {conductor} outside file range")
                rows += 1
                vals = {sid: int(m.group(g)) for sid, g in SERIES.items()}
                if any(not (LO <= v < HI) for v in vals.values()):
                    dropped += 1
                    continue
                for sid, v in vals.items():
                    expected[sid].append(v)
        rows_total += rows
        dropped_total += dropped
        st = stats_by_file.get(name)
        if not st or st["rows"] != rows or st["dropped_overflow"] != dropped or st["kept"] != rows - dropped:
            fail(f"{name}: build stats disagree (rows={rows} dropped={dropped} stats={st and {k: st[k] for k in ('rows', 'kept', 'dropped_overflow')}})")
        if dropped * 100 > rows:
            fail(f"{name}: more than 1% of rows dropped for int64 overflow ({dropped}/{rows})")
        for sid, vals in expected.items():
            row = index.get((sid, f"allcurves/{name}"))
            if row is None:
                fail(f"missing index row for {sid} {name}")
            want = b"".join(struct.pack("<q", v) for v in vals)
            sample_path = data_root / row["sample_path"]
            got = sample_path.read_bytes()
            if got != want:
                fail(f"{sid} {name}: sample bytes differ from independent re-derivation")
            stored = [v for (v,) in struct.iter_unpack("<q", got)]
            checks = {
                "dataset_id": DATASET_ID,
                "numeric_kind": "int",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(got),
                "value_count": len(stored),
                "rows_in_source": rows,
                "rows_dropped_overflow": dropped,
                "min": min(stored),
                "max": max(stored),
                "sha256": hashlib.sha256(got).hexdigest(),
                "conductor_range": [n0, n1],
            }
            for key, value in checks.items():
                if row.get(key) != value:
                    fail(f"{sid} {name}: index {key}={row.get(key)!r} expected {value!r}")
            if len(stored) < 1000:
                fail(f"{sid} {name}: only {len(stored)} values")
            distinct = len(set(stored))
            if distinct < 100 or min(stored) >= 0 or max(stored) <= 0:
                fail(f"{sid} {name}: degenerate sample (distinct={distinct} min={min(stored)} max={max(stored)})")
            wide[sid][0] += sum(1 for v in stored if not (-(2**31) <= v < 2**31))
            wide[sid][1] += len(stored)
            totals[sid][0] += 1
            totals[sid][1] += len(got)
        print(f"verified {name} rows={rows} kept={rows - dropped} dropped_overflow={dropped}")

    for sid, (n_wide, n_all) in wide.items():
        print(f"{sid}: values outside int32 = {n_wide}/{n_all} ({100.0 * n_wide / n_all:.3f}%)")
        if n_wide * 1000 < n_all:
            fail(f"{sid}: fewer than 0.1% of values leave the int32 range; not a genuine 64-bit series")
    if stats["rows_total"] != rows_total or stats["rows_dropped_overflow"] != dropped_total:
        fail("build stats totals disagree with re-derivation")
    declared = manifest.get("processing", {}).get("overflow_dropped_rows_total")
    if declared != dropped_total:
        fail(f"manifest processing.overflow_dropped_rows_total={declared!r} but re-derived {dropped_total}")
    declared_rows = manifest.get("processing", {}).get("source_rows_total")
    if declared_rows != rows_total:
        fail(f"manifest processing.source_rows_total={declared_rows!r} but re-derived {rows_total}")
    series_decl = {s["id"]: s for s in manifest.get("series", [])}
    for sid, (count, size) in totals.items():
        s = series_decl.get(sid)
        if not s or s.get("sample_count") != count or s.get("total_size_bytes") != size:
            fail(f"manifest series {sid} counts disagree: realized samples={count} bytes={size}")
    print(
        f"verify_ok files={len(resources)} rows_total={rows_total} dropped_overflow={dropped_total} "
        + " ".join(f"{sid}:samples={c},bytes={b}" for sid, (c, b) in totals.items())
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
