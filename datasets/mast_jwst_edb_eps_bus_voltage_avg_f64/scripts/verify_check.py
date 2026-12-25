#!/usr/bin/env python3
"""Independent verification (does not import edb_day.py or build.py).

Re-reads every downloaded CSV with the csv module and Decimal arithmetic,
re-derives the kept rows with its own date-prefix rule, re-checks cadence,
degeneracy and the 10-decimal export lattice with its own arithmetic, and
checks samples, index, pins and manifest totals against that re-derivation.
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
from collections import Counter
from decimal import Decimal
from pathlib import Path

DATASET_ID = "mast_jwst_edb_eps_bus_voltage_avg_f64"
SERIES_ID = "se_zbusvlt_bus_voltage_avg_f64"
MNEMONIC = "SE_ZBUSVLT"
MIN_ROWS = 50_000
MAX_ROWS = 86_000
MIN_DISTINCT = 3
MAX_MODE_FRACTION = 0.80
MIN_CADENCE_FRACTION = 0.99
MIN_V = Decimal(30)
MAX_V = Decimal(33)
# Averaged-ADC lattice (one third of the single-reading step), checked in
# exact Decimal arithmetic: |v - k*STEP| <= TOL with k = round(v/STEP).
STEP = Decimal("0.0024415552707065")
TOL = Decimal("6e-11")
MAX_SHIFT = 10


def fail(msg: str) -> None:
    sys.exit(f"VERIFY FAIL: {msg}")


def stamp_us(stamp: str) -> int:
    """Microseconds since midnight from 'YYYY-MM-DD HH:MM:SS[.ffffff]' by
    string slicing (independent of datetime parsing)."""
    hh, mm, rest = stamp[11:].split(":")
    if "." in rest:
        ss, frac = rest.split(".")
        frac = (frac + "000000")[:6]
    else:
        ss, frac = rest, "000000"
    return ((int(hh) * 60 + int(mm)) * 60 + int(ss)) * 1_000_000 + int(frac)


def rederive(raw: bytes, day: str) -> tuple[list[float], int, int, set]:
    """Return (kept values, count of values not on the 1e-10 export lattice
    or off the averaged-ADC lattice, count of kept spacings within
    1.000..1.048 s, set of lattice codes)."""
    reader = csv.reader(io.StringIO(raw.decode("ascii")))
    header = next(reader)
    if header != ["theTime", "MJD", "euvalue", "sqldataType"]:
        fail(f"{day}: header {header}")
    kept: list[float] = []
    off_lattice = 0
    on_cadence = 0
    prev = ""
    prev_us = None
    codes: set[int] = set()
    lattice_memo: dict[str, int | None] = {}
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
        if not d.is_finite() or not MIN_V <= d <= MAX_V:
            fail(f"{day}: value {row[2]}")
        if row[2] not in lattice_memo:
            k = int((d / STEP).to_integral_value())
            lattice_memo[row[2]] = k if abs(d - k * STEP) <= TOL else None
        k = lattice_memo[row[2]]
        if d.as_tuple().exponent < -10 or k is None:
            off_lattice += 1
        else:
            codes.add(k)
        us = stamp_us(stamp)
        if prev_us is not None and 1_000_000 <= us - prev_us <= 1_048_000:
            on_cadence += 1
        prev_us = us
        kept.append(float(d))
    return kept, off_lattice, on_cadence, codes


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
    modes: list[float] = []
    all_codes: set[int] = set()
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
        kept, off, on_cadence, codes = rederive(raw, src_day)
        off_lattice_total += off
        n = len(kept)
        if not MIN_ROWS <= n <= MAX_ROWS or n != int(p["rows_kept"]):
            fail(f"{src_day}: {n} kept rows (plan {p['rows_kept']})")
        if on_cadence / (n - 1) < MIN_CADENCE_FRACTION:
            fail(f"{src_day}: only {on_cadence / (n - 1):.4f} of spacings at 1.024 s")
        name = src_day.replace("-", "") + ".f64"
        blob = (sample_dir / name).read_bytes()
        if blob != b"".join(struct.pack("<d", v) for v in kept):
            fail(f"{src_day}: sample bytes differ from independent re-derivation")
        stored = [v for (v,) in struct.iter_unpack("<d", blob)]
        counts = Counter(stored)
        distinct = len(counts)
        mode_fraction = counts.most_common(1)[0][1] / n
        if len(codes) != distinct:
            fail(f"{src_day}: {len(codes)} lattice codes != {distinct} distinct doubles")
        if distinct < MIN_DISTINCT or min(stored) == max(stored) or mode_fraction > MAX_MODE_FRACTION:
            fail(f"{src_day}: degenerate ({distinct} distinct, mode fraction {mode_fraction:.4f})")
        if not all(math.isfinite(v) for v in stored):
            fail(f"{src_day}: non-finite value")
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
            "lattice_code_min": min(codes), "lattice_code_max": max(codes),
        }
        for k, v in want.items():
            if ix.get(k) != v:
                fail(f"{src_day}: index {k}={ix.get(k)!r}, expected {v!r}")
        if abs(ix.get("mode_fraction", -1) - mode_fraction) > 1e-6:
            fail(f"{src_day}: index mode_fraction {ix.get('mode_fraction')} != {mode_fraction:.6f}")
        modes.append(mode_fraction)
        all_codes |= codes
        total_bytes += len(blob)
        total_values += n

    if off_lattice_total:
        fail(f"{off_lattice_total} values carry more than 10 decimals or lie off the averaged-ADC lattice")
    if ser["sample_count"] != len(index):
        fail(f"manifest sample_count {ser['sample_count']} != {len(index)}")
    if ser["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {ser['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    counts_n = sorted(r["value_count"] for r in index)
    print(json.dumps({"samples": len(index), "total_size_bytes": total_bytes,
                      "total_values": total_values, "median_values": counts_n[len(counts_n) // 2],
                      "mode_fraction_range": [round(min(modes), 4), round(max(modes), 4)],
                      "lattice_codes": sorted(all_codes),
                      "replaced_days": sum(1 for p in plan if p["source_day"] != p["nominal_day"])}))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
