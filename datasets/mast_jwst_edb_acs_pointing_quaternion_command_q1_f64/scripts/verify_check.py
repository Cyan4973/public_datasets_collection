#!/usr/bin/env python3
"""Independent verification (does not import edb_day.py or build.py).

Re-reads every downloaded CSV with the csv module and Decimal arithmetic,
re-derives the kept rows with its own date rule, and checks samples, index,
pins and manifest totals against that re-derivation.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import math
import struct
import sys
import tomllib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "mast_jwst_edb_acs_pointing_quaternion_command_q1_f64"
SERIES_ID = "sa_zptqcmd1_q1_f64"
MNEMONIC = "SA_ZPTQCMD1"
MIN_ROWS = 80_000
MIN_DISTINCT = 64
MAX_SHIFT = 5


def fail(msg: str) -> None:
    sys.exit(f"VERIFY FAIL: {msg}")


def rederive(raw: bytes, day: str) -> tuple[list[float], int]:
    """Return (kept values, count of values not on the 1e-10 lattice)."""
    reader = csv.reader(io.StringIO(raw.decode("ascii")))
    header = next(reader)
    if header != ["theTime", "MJD", "euvalue", "sqldataType"]:
        fail(f"{day}: header {header}")
    kept: list[float] = []
    off_lattice = 0
    prev = ""
    for row in reader:
        if not row:
            continue
        if len(row) != 4 or row[3] != "float":
            fail(f"{day}: bad row {row}")
        stamp = row[0]
        # Fixed-width ISO stamps sort lexically; fractional part optional.
        key = stamp if "." in stamp else stamp + ".000000"
        if key < prev:
            fail(f"{day}: time disorder at {stamp}")
        prev = key
        if stamp[:10] != day:
            continue
        d = Decimal(row[2])
        if not d.is_finite() or abs(d) > 1:
            fail(f"{day}: value {row[2]}")
        if d.as_tuple().exponent < -10:
            off_lattice += 1
        kept.append(float(d))
    return kept, off_lattice


def main() -> int:
    recipe = Path(sys.argv[1])
    data = Path(sys.argv[2])
    dl = data / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    ser = series[0]

    days = list(csv.DictReader(open(recipe / "days.tsv"), delimiter="\t"))
    plan = list(csv.DictReader(open(dl / "download_plan.tsv"), delimiter="\t"))
    if len(plan) != len(days) or [p["nominal_day"] for p in plan] != [d["nominal_day"] for d in days]:
        fail("plan does not match days.tsv")
    index = [json.loads(l) for l in open(data / "index" / DATASET_ID / "samples.jsonl")]
    if len(index) != len(plan):
        fail(f"index rows {len(index)} != plan rows {len(plan)}")

    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected = sorted(p["source_day"].replace("-", "") + ".f64" for p in plan)
    if on_disk != expected:
        fail("sample files on disk differ from plan")

    sources_seen = set()
    hashes = set()
    total_bytes = total_values = off_lattice_total = 0
    for d_row, p, ix in zip(days, plan, index):
        nominal = dt.date.fromisoformat(p["nominal_day"])
        src_day = p["source_day"]
        shift = (dt.date.fromisoformat(src_day) - nominal).days
        if not 0 <= shift <= MAX_SHIFT:
            fail(f"{src_day} is {shift} days from nominal {nominal}")
        if src_day in sources_seen:
            fail(f"source day {src_day} used twice")
        sources_seen.add(src_day)
        if d_row["source_day"] != "-":
            for k in ("source_day", "rows_kept", "csv_bytes", "csv_sha256"):
                if d_row[k] != p[k]:
                    fail(f"{nominal}: {k} plan {p[k]} != pin {d_row[k]}")
        raw = (dl / "days" / f"{MNEMONIC}_{src_day}.csv").read_bytes()
        if hashlib.sha256(raw).hexdigest() != p["csv_sha256"] or len(raw) != int(p["csv_bytes"]):
            fail(f"{src_day}: CSV differs from plan")
        kept, off = rederive(raw, src_day)
        off_lattice_total += off
        n = len(kept)
        if n < MIN_ROWS or n != int(p["rows_kept"]):
            fail(f"{src_day}: {n} kept rows (plan {p['rows_kept']})")
        name = src_day.replace("-", "") + ".f64"
        blob = (sample_dir / name).read_bytes()
        if blob != b"".join(struct.pack("<d", v) for v in kept):
            fail(f"{src_day}: sample bytes differ from independent re-derivation")
        stored = [v for (v,) in struct.iter_unpack("<d", blob)]
        distinct = len(set(stored))
        if distinct < MIN_DISTINCT or min(stored) == max(stored):
            fail(f"{src_day}: degenerate ({distinct} distinct)")
        if not all(math.isfinite(v) and -1.0 <= v <= 1.0 for v in stored):
            fail(f"{src_day}: value out of range")
        h = hashlib.sha256(blob).hexdigest()
        if h in hashes:
            fail(f"{src_day}: duplicate sample")
        hashes.add(h)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 8,
            "sample_size_bytes": len(blob), "value_count": n,
            "source_day": src_day, "nominal_day": p["nominal_day"],
            "min": min(stored), "max": max(stored), "distinct_values": distinct,
            "sample_sha256": h, "source_csv_sha256": p["csv_sha256"],
        }
        for k, v in want.items():
            if ix.get(k) != v:
                fail(f"{src_day}: index {k}={ix.get(k)!r}, expected {v!r}")
        total_bytes += len(blob)
        total_values += n

    if off_lattice_total:
        fail(f"{off_lattice_total} values carry more than 10 decimals (lattice claim broken)")
    if ser["sample_count"] != len(index):
        fail(f"manifest sample_count {ser['sample_count']} != {len(index)}")
    if ser["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {ser['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    counts = sorted(r["value_count"] for r in index)
    print(json.dumps({"samples": len(index), "total_size_bytes": total_bytes,
                      "total_values": total_values, "median_values": counts[len(counts) // 2],
                      "replaced_days": sum(1 for p in plan if p["source_day"] != p["nominal_day"])}))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
