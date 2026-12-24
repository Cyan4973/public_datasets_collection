#!/usr/bin/env python3
"""Independently re-derive and check the NSO R1 drive-torque samples (local files only).

Checks, per pinned day:
  * the downloaded footer tail and column chunk re-decode to exactly the sample bytes
    after the same missing-value policy (drop nulls and NaN, keep stored order)
  * value count == footer rows - footer null_count - NaN count
  * sample min/max equal the parquet writer's own column statistics
  * all values finite, on the 0.001 kN*m lattice, >= 100 distinct bit patterns,
    not constant, not a near-constant fill (< 80% one value)
  * index row fields, sha256, sizes; no stray sample files
and globally that the manifest's sample_count and total_size_bytes equal the realized output.

usage: verify.py <data_root> <recipe_dir>
"""

from __future__ import annotations

import collections
import hashlib
import json
import math
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nso_common as C  # noqa: E402
import nso_pq as P  # noqa: E402


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def main(data_root: str, recipe_dir: str) -> None:
    root = Path(data_root)
    days = C.load_days(recipe_dir)
    manifest = tomllib.loads((Path(recipe_dir) / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != C.SERIES_ID:
        fail("manifest must declare exactly one primary series " + C.SERIES_ID)
    ser = series[0]
    idx_path = root / "index" / C.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(days):
        fail(f"index has {len(index)} rows, {len(days)} days pinned")
    out_dir = root / ser["output_path"]
    on_disk = sorted(f.name for f in out_dir.iterdir())
    expected_names = sorted(Path(C.paths(root, r["date"])["sample_rel"]).name for r in days)
    if on_disk != expected_names:
        fail(f"sample directory content mismatch: {set(on_disk) ^ set(expected_names)}")
    total = 0
    values_total = 0
    for r, row in zip(days, index):
        p = C.paths(root, r["date"])
        want = {
            "dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "sample_path": p["sample_rel"],
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "utc_day": r["date"], "source_key": r["key"],
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{r['date']}: index {k}={row.get(k)!r}, expected {v!r}")
        data = (root / p["sample_rel"]).read_bytes()
        if len(data) != row["sample_size_bytes"] or len(data) % 8 or len(data) // 8 != row["value_count"]:
            fail(f"{r['date']}: size fields inconsistent")
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            fail(f"{r['date']}: sha256 mismatch")
        vals = array("d")
        vals.frombytes(data)
        if sys.byteorder != "little":
            vals.byteswap()
        n = len(vals)
        if n < 1000:
            fail(f"{r['date']}: only {n} values")
        bad_lattice = 0
        for v in vals:
            if not math.isfinite(v):
                fail(f"{r['date']}: non-finite value in sample")
            if abs(v * C.LATTICE - round(v * C.LATTICE)) > 1e-6:
                bad_lattice += 1
        if bad_lattice:
            fail(f"{r['date']}: {bad_lattice} values off the 0.001 lattice")
        counts = collections.Counter(data[i : i + 8] for i in range(0, len(data), 8))
        if len(counts) < C.MIN_DISTINCT:
            fail(f"{r['date']}: {len(counts)} distinct values (degenerate)")
        if counts.most_common(1)[0][1] >= 0.8 * n:
            fail(f"{r['date']}: one value fills >= 80% of the sample")
        vmin, vmax = min(vals), max(vals)
        if vmin == vmax:
            fail(f"{r['date']}: constant sample")
        if vmin != r["stat_min"] or vmax != r["stat_max"]:
            fail(f"{r['date']}: sample min/max {vmin}/{vmax} != parquet statistics {r['stat_min']}/{r['stat_max']}")
        if row["min"] != vmin or row["max"] != vmax or row["distinct_bit_patterns"] != len(counts):
            fail(f"{r['date']}: index min/max/distinct disagree with stored values")
        # independent re-derivation from the downloaded parquet bytes
        meta = P.parse_footer(p["tail"].read_bytes(), r["size"])
        info = P.column_info(meta, C.COLUMN)
        C.check_info(info, r)
        decoded, _ = P.decode_double_chunk(p["chunk"].read_bytes(), info)
        nulls = sum(1 for v in decoded if v is None)
        nans = sum(1 for v in decoded if v is not None and v != v)
        if nulls != r["null_count"] or n != r["num_values"] - nulls - nans:
            fail(f"{r['date']}: count mismatch (rows {r['num_values']}, nulls {nulls}, nans {nans}, kept {n})")
        rederived = array("d", [v for v in decoded if v is not None and v == v])
        if sys.byteorder != "little":
            rederived.byteswap()
        if rederived.tobytes() != data:
            fail(f"{r['date']}: re-derived values differ from the sample bytes")
        total += len(data)
        values_total += n
        print(f"{r['date']}: ok n={n} distinct={len(counts)} min={vmin} max={vmax}", flush=True)
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(index)}/{total}")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: {len(index)} samples, {values_total} values, {total} bytes")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
