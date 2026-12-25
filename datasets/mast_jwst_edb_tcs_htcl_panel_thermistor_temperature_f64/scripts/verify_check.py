#!/usr/bin/env python3
"""Independent verification (does not import edb_day.py or build.py).

Re-reads every downloaded CSV with the csv module and Decimal arithmetic,
re-derives the kept rows with its own date-prefix rule, re-checks cadence,
heater-cycling degeneracy (distinct count, mode share) and the calibration
lattice with its own arithmetic, and checks samples, index, pins and manifest
totals against that re-derivation.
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

DATASET_ID = "mast_jwst_edb_tcs_htcl_panel_thermistor_temperature_f64"
SERIES_ID = "tcs_htcl_panel_thermistor_temperature_f64"
KEPT_MNEMONICS = {
    "ST_ZTC1FGSIA", "ST_ZTC1MIRIA", "ST_ZTC2FGSIA", "ST_ZTC2MIRIA",
    "ST_ZTC2NRCDA", "ST_ZTC3FGSIA", "ST_ZTC3NRCDA",
}
MIN_ROWS = 2_000
MAX_ROWS = 2_700
MIN_DISTINCT = 8
MAX_MODE_FRACTION = 0.80          # >= this share is unusable
MIN_CADENCE_FRACTION = 0.99
CAD_LO_MS, CAD_HI_MS = 32_000, 33_500
MIN_K = Decimal(270)
MAX_K = Decimal(295)
MAX_SHIFT = 10
# Calibration-lattice local step (K) as a cubic in (T - 281), evaluated in
# Decimal; same pre-declared model as the build, coded independently.
STEP_C = [Decimal("0.02346739426864079"), Decimal("0.0002286262466253296"),
          Decimal("7.775767596172555e-06"), Decimal("8.663944479547412e-06")]
LATTICE_TOL = Decimal("0.1")
LATTICE_MAX_CHECK = Decimal("25.5")   # wider coverage holes are not tested


def fail(msg: str) -> None:
    sys.exit(f"VERIFY FAIL: {msg}")


def stamp_ms(stamp: str) -> int:
    """Milliseconds since midnight from 'YYYY-MM-DD HH:MM:SS[.ffffff]' by
    string slicing (independent of datetime parsing)."""
    hh, mm, rest = stamp[11:].split(":")
    ss, _, frac = rest.partition(".")
    frac = (frac + "000")[:3]
    return ((int(hh) * 60 + int(mm)) * 60 + int(ss)) * 1000 + int(frac)


def step_at(t: Decimal) -> Decimal:
    x = t - 281
    return STEP_C[0] + x * (STEP_C[1] + x * (STEP_C[2] + x * STEP_C[3]))


def lattice_bad(levels: list[Decimal]) -> int:
    """Number of adjacent level pairs whose spacing is not within LATTICE_TOL
    of a positive whole number of local calibration steps (spacings above 25.5
    steps are coverage holes and are not tested)."""
    bad = 0
    for a, b in zip(levels, levels[1:]):
        r = (b - a) / step_at((a + b) / 2)
        if r > LATTICE_MAX_CHECK:
            continue
        k = r.to_integral_value()
        if k < 1 or abs(r - k) > LATTICE_TOL:
            bad += 1
    return bad


def rederive(raw: bytes, day: str) -> tuple[list[float], int, int, list[Decimal]]:
    """Return (kept values, count of values with more than 10 decimals,
    count of kept spacings within 32.0..33.5 s, sorted distinct Decimals)."""
    reader = csv.reader(io.StringIO(raw.decode("ascii")))
    header = next(reader)
    if header != ["theTime", "MJD", "euvalue", "sqldataType"]:
        fail(f"{day}: header {header}")
    kept: list[float] = []
    texts: set[str] = set()
    too_fine = 0
    on_cadence = 0
    prev = ""
    prev_ms = None
    for row in reader:
        if not row:
            continue
        if len(row) != 4 or row[3] != "float":
            fail(f"{day}: bad row {row}")
        stamp = row[0]
        key = stamp if "." in stamp else stamp + ".000000"
        if key < prev:
            fail(f"{day}: time disorder at {stamp}")
        prev = key
        if stamp[:10] != day:
            continue
        d = Decimal(row[2])
        if not d.is_finite() or not MIN_K <= d <= MAX_K:
            fail(f"{day}: value {row[2]}")
        if d.as_tuple().exponent < -10:
            too_fine += 1
        texts.add(row[2])
        ms = stamp_ms(stamp)
        if prev_ms is not None and CAD_LO_MS <= ms - prev_ms <= CAD_HI_MS:
            on_cadence += 1
        prev_ms = ms
        kept.append(float(d))
    levels = sorted({Decimal(t) for t in texts})
    return kept, too_fine, on_cadence, levels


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
    key = lambda r: (r["nominal_day"], r["mnemonic"])  # noqa: E731
    if len(plan) != len(days) or [key(p) for p in plan] != [key(d) for d in days]:
        fail("plan does not match days.tsv")
    if {d["mnemonic"] for d in days} != KEPT_MNEMONICS:
        fail("days.tsv mnemonics differ from the seven heater-cycled A-side panels")
    index = [json.loads(l) for l in open(data / "index" / DATASET_ID / "samples.jsonl")]
    if len(index) != len(plan):
        fail(f"index rows {len(index)} != plan rows {len(plan)}")

    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected = sorted(f"{p['mnemonic']}_{p['source_day'].replace('-', '')}.f64" for p in plan)
    if on_disk != expected:
        fail("sample files on disk differ from plan")

    sources_seen = set()
    hashes = set()
    total_bytes = total_values = 0
    modes: list[float] = []
    per_mn: dict[str, list[int]] = {}
    all_levels: set[Decimal] = set()
    for d_row, p, ix in zip(days, plan, index):
        mn = p["mnemonic"]
        nominal = dt.date.fromisoformat(p["nominal_day"])
        src_day = p["source_day"]
        shift = (dt.date.fromisoformat(src_day) - nominal).days
        if not 0 <= shift <= MAX_SHIFT:
            fail(f"{mn} {src_day} is {shift} days from nominal {nominal}")
        if (mn, src_day) in sources_seen:
            fail(f"source {mn} {src_day} used twice")
        sources_seen.add((mn, src_day))
        if d_row["source_day"] != "-":
            for k in ("source_day", "rows_kept", "csv_bytes", "csv_sha256"):
                if d_row[k] != p[k]:
                    fail(f"{mn} {nominal}: {k} plan {p[k]} != pin {d_row[k]}")
        raw = (dl / "days" / f"{mn}_{src_day}.csv").read_bytes()
        if hashlib.sha256(raw).hexdigest() != p["csv_sha256"] or len(raw) != int(p["csv_bytes"]):
            fail(f"{mn} {src_day}: CSV differs from plan")
        kept, too_fine, on_cadence, levels = rederive(raw, src_day)
        n = len(kept)
        if too_fine:
            fail(f"{mn} {src_day}: {too_fine} values with more than 10 decimals")
        if not MIN_ROWS <= n <= MAX_ROWS or n != int(p["rows_kept"]):
            fail(f"{mn} {src_day}: {n} kept rows (plan {p['rows_kept']})")
        if on_cadence / (n - 1) < MIN_CADENCE_FRACTION:
            fail(f"{mn} {src_day}: only {on_cadence / (n - 1):.4f} of spacings at 32.768 s")
        bad = lattice_bad(levels)
        if bad:
            fail(f"{mn} {src_day}: {bad} level spacings off the calibration lattice")
        name = f"{mn}_{src_day.replace('-', '')}.f64"
        blob = (sample_dir / name).read_bytes()
        if blob != b"".join(struct.pack("<d", v) for v in kept):
            fail(f"{mn} {src_day}: sample bytes differ from independent re-derivation")
        stored = [v for (v,) in struct.iter_unpack("<d", blob)]
        counts = Counter(stored)
        distinct = len(counts)
        mode_fraction = counts.most_common(1)[0][1] / n
        if distinct != len(levels):
            fail(f"{mn} {src_day}: {distinct} distinct doubles != {len(levels)} distinct decimals")
        if distinct < MIN_DISTINCT or min(stored) == max(stored) or mode_fraction >= MAX_MODE_FRACTION:
            fail(f"{mn} {src_day}: degenerate ({distinct} distinct, mode fraction {mode_fraction:.4f})")
        if not all(math.isfinite(v) for v in stored):
            fail(f"{mn} {src_day}: non-finite value")
        h = hashlib.sha256(blob).hexdigest()
        if h in hashes:
            fail(f"{mn} {src_day}: duplicate sample")
        hashes.add(h)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 8,
            "sample_size_bytes": len(blob), "value_count": n,
            "mnemonic": mn, "source_day": src_day, "nominal_day": p["nominal_day"],
            "min": min(stored), "max": max(stored), "distinct_values": distinct,
            "sample_sha256": h, "source_csv_sha256": p["csv_sha256"],
        }
        for k, v in want.items():
            if ix.get(k) != v:
                fail(f"{mn} {src_day}: index {k}={ix.get(k)!r}, expected {v!r}")
        if abs(ix.get("mode_fraction", -1) - mode_fraction) > 1e-6:
            fail(f"{mn} {src_day}: index mode_fraction {ix.get('mode_fraction')} != {mode_fraction:.6f}")
        modes.append(mode_fraction)
        per_mn.setdefault(mn, []).append(distinct)
        all_levels.update(levels)
        total_bytes += len(blob)
        total_values += n

    if lattice_bad(sorted(all_levels)):
        fail("union of all levels is not a consistent calibration lattice")
    if ser["sample_count"] != len(index):
        fail(f"manifest sample_count {ser['sample_count']} != {len(index)}")
    if ser["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {ser['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    counts_n = sorted(r["value_count"] for r in index)
    print(json.dumps({
        "samples": len(index), "total_size_bytes": total_bytes,
        "total_values": total_values, "median_values": counts_n[len(counts_n) // 2],
        "mode_fraction_range": [round(min(modes), 4), round(max(modes), 4)],
        "distinct_levels_all_samples": len(all_levels),
        "distinct_per_day_by_mnemonic": {m: [min(v), max(v)] for m, v in sorted(per_mn.items())},
        "replaced_days": sum(1 for p in plan if p["source_day"] != p["nominal_day"]),
    }, sort_keys=True))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
