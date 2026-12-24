#!/usr/bin/env python3
"""Build NDBC stdmet dominant wave period (DPD) samples as uint16 centiseconds.

Policy (mirrored independently in dpd_verify.py):
- Line 1 is the stdmet header '#YY MM DD hh mm WDIR ... DPD ...'; the first
  five names must be YY MM DD hh mm and the DPD column is found BY NAME.
  Otherwise the file is excluded (reason header).  Line 2 must be the units
  line ('#yr mo dy hr mn ...').  Any later '#' line, or a data row whose
  token count differs from the header, or whose five time tokens are not all
  digits, excludes the file (reason row_shape).
- DPD token '99.00' (exact token match) is the NDBC missing code and is
  dropped.  Every other DPD token must be a member of the allowed set: the
  text form (2 decimals, round half up) of 1/f for the 47 NDBC nondirectional
  band centres f, taken verbatim from the swden header (.0200 .0325 ... .4850).
  One non-member token excludes the WHOLE file (reason off_lattice): such
  files come from CDIP / partner wave processing on another band set.
- Files with fewer than MIN_VALID (1000) kept values are excluded
  (short_record); files with fewer than MIN_DISTINCT (8) distinct values are
  excluded (degenerate).
- A kept file is one sample: the DPD values in native file row order, stored
  as int(token without the dot) == round(float(token) * 100), '<H'.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import re
import struct
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

DATASET_ID = "noaa_ndbc_stdmet_dominant_wave_period_centisec_u16"
SERIES = "dpd_dominant_wave_period_centisec_u16"
MIN_VALID = 1000
MIN_DISTINCT = 8
MISSING = "99.00"
# NDBC 47-band nondirectional spectrum band centres (Hz), verbatim from the
# swden header line (e.g. swden/41001w2012.txt.gz).
SWDEN_BANDS = (
    ".0200 .0325 .0375 .0425 .0475 .0525 .0575 .0625 .0675 .0725 .0775 .0825 "
    ".0875 .0925 .1000 .1100 .1200 .1300 .1400 .1500 .1600 .1700 .1800 .1900 "
    ".2000 .2100 .2200 .2300 .2400 .2500 .2600 .2700 .2800 .2900 .3000 .3100 "
    ".3200 .3300 .3400 .3500 .3650 .3850 .4050 .4250 .4450 .4650 .4850"
).split()
FILE_RE = re.compile(r"^(\d{5})h(\d{4})\.txt\.gz$")


def allowed_tokens() -> dict[str, int]:
    out: dict[str, int] = {}
    for b in SWDEN_BANDS:
        tok = str((Decimal(1) / Decimal(b)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        out[tok] = int(tok.replace(".", ""))
    assert len(SWDEN_BANDS) == 47 and len(out) == 47
    # coarse low-frequency bands and the 0.02 Hz band map exactly
    for tok in ("50.00", "30.77", "26.67", "23.53", "21.05", "19.05", "17.39",
                "16.00", "14.81", "13.79", "12.90", "12.12", "11.43", "10.81",
                "10.00", "3.13", "2.06"):
        assert tok in out, tok
    for tok, v in out.items():
        assert v == round(float(tok) * 100), tok
    return out


ALLOWED = allowed_tokens()


class Excluded(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


EPOCH = dt.datetime(1970, 1, 1)


def minutes(tok: list[str]) -> int:
    """Minutes since 1970-01-01 of a row's YY MM DD hh mm tokens (UTC)."""
    d = dt.datetime(int(tok[0]), int(tok[1]), int(tok[2]), int(tok[3]), int(tok[4]))
    return (d - EPOCH).days * 1440 + d.hour * 60 + d.minute


def parse(path: Path, year: int) -> dict:
    with gzip.open(path, "rt", encoding="ascii", errors="strict") as fh:
        lines = fh.read().splitlines()
    if len(lines) < 3:
        raise Excluded("header", "fewer than 3 lines")
    if not lines[0].startswith("#"):
        raise Excluded("header", "line 1 not a '#' header")
    names = lines[0][1:].split()
    if names[:5] != ["YY", "MM", "DD", "hh", "mm"] or names.count("DPD") != 1:
        raise Excluded("header", f"header {lines[0][:60]!r}")
    col = names.index("DPD")
    if not lines[1].startswith("#yr"):
        raise Excluded("header", f"line 2 not units: {lines[1][:40]!r}")
    vals: list[int] = []
    rows = missing = off_year = 0
    row_t: list[int] = []
    dpd_t: list[int] = []
    for lineno, line in enumerate(lines[2:], start=3):
        if not line.strip():
            continue
        if line.startswith("#"):
            raise Excluded("row_shape", f"line {lineno}: extra comment line")
        tok = line.split()
        if len(tok) != len(names) or not all(t.isdigit() for t in tok[:5]):
            raise Excluded("row_shape", f"line {lineno}: {len(tok)} tokens")
        rows += 1
        if int(tok[0]) != year:
            off_year += 1
        t = minutes(tok)
        row_t.append(t)
        d = tok[col]
        if d == MISSING:
            missing += 1
            continue
        v = ALLOWED.get(d)
        if v is None:
            raise Excluded("off_lattice", f"line {lineno}: DPD {d!r} not a 47-band reciprocal")
        vals.append(v)
        dpd_t.append(t)
    return {"values": vals, "rows": rows, "missing": missing, "off_year_rows": off_year,
            "row_step_min": median_step(row_t), "dpd_step_min": median_step(dpd_t)}


def median_step(ts: list[int]) -> int | None:
    d = sorted(b - a for a, b in zip(ts, ts[1:]))
    return d[(len(d) - 1) // 2] if d else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--pinned", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    data_root: Path = args.data_root
    out_dir = data_root / "samples" / DATASET_ID / SERIES
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    pinned = []
    for line in args.pinned.read_text().splitlines()[1:]:
        if line.strip():
            pinned.append(line.split("\t")[0])
    pinned.sort()

    index_rows, excluded = [], []
    tot_values = tot_missing = 0
    cadence: dict[str, int] = {}
    for fname in pinned:
        m = FILE_RE.match(fname)
        if not m:
            raise SystemExit(f"bad pinned name {fname}")
        station, year = m.group(1), int(m.group(2))
        if not 2010 <= year <= 2018:
            raise SystemExit(f"year out of window: {fname}")
        path = args.downloads / fname
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        try:
            r = parse(path, year)
            vals = r["values"]
            if len(vals) < MIN_VALID:
                raise Excluded("short_record", f"{len(vals)} values")
            if len(set(vals)) < MIN_DISTINCT:
                raise Excluded("degenerate", f"{len(set(vals))} distinct values")
        except Excluded as e:
            excluded.append({"file": fname, "reason": e.reason, "detail": e.detail})
            continue
        payload = struct.pack(f"<{len(vals)}H", *vals)
        out = out_dir / f"{station}h{year}.bin"
        out.write_bytes(payload)
        cadence[str(r["row_step_min"])] = cadence.get(str(r["row_step_min"]), 0) + 1
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_file": fname,
            "station_id": station,
            "year": year,
            "rows": r["rows"],
            "missing_dpd_rows": r["missing"],
            "off_year_rows": r["off_year_rows"],
            "row_step_minutes_median": r["row_step_min"],
            "dpd_step_minutes_median": r["dpd_step_min"],
            "distinct_values": len(set(vals)),
            "min": min(vals),
            "max": max(vals),
        })
        tot_values += len(vals)
        tot_missing += r["missing"]

    with (idx_dir / "samples.jsonl").open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    reasons: dict[str, int] = {}
    for e in excluded:
        reasons[e["reason"]] = reasons.get(e["reason"], 0) + 1
    stats = {
        "dataset_id": DATASET_ID,
        "pinned_files": len(pinned),
        "emitted_samples": len(index_rows),
        "excluded_count_by_reason": dict(sorted(reasons.items())),
        "excluded_files": excluded,
        "total_values": tot_values,
        "primary_bytes": 2 * tot_values,
        "dropped_missing_dpd_rows": tot_missing,
        "stations": len({r["station_id"] for r in index_rows}),
        "samples_by_year": {str(y): sum(1 for r in index_rows if r["year"] == y) for y in range(2010, 2019)},
        "samples_by_row_step_minutes": dict(sorted(cadence.items())),
        "samples_by_dpd_step_minutes": _count(r["dpd_step_minutes_median"] for r in index_rows),
        "policy": {"min_valid": MIN_VALID, "min_distinct": MIN_DISTINCT, "missing": MISSING,
                   "allowed_tokens": sorted(ALLOWED, key=float)},
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    print(f"samples={len(index_rows)} excluded={len(excluded)} {stats['excluded_count_by_reason']} "
          f"values={tot_values} primary_bytes={2 * tot_values} stations={stats['stations']} "
          f"dropped_missing={tot_missing} by_year={stats['samples_by_year']} "
          f"row_step={stats['samples_by_row_step_minutes']} dpd_step={stats['samples_by_dpd_step_minutes']}")
    if not index_rows:
        raise SystemExit("no samples emitted")
    return 0


def _count(it) -> dict[str, int]:
    c: dict[str, int] = {}
    for x in it:
        c[str(x)] = c.get(str(x), 0) + 1
    return dict(sorted(c.items()))


if __name__ == "__main__":
    sys.exit(main())
