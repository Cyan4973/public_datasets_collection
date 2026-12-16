#!/usr/bin/env python3
"""Build NDBC historical swdir (alpha1) station-year grids as uint16 LE samples.

Policy (mirrored independently in swdir_verify.py):
- The first '#' line of each file is the frequency header; its 47 band labels
  must equal CANONICAL_BANDS exactly, otherwise the file is excluded
  (reason band_layout).  Further '#' lines are skipped.
- Every data row must have 5 date/time tokens (year 2022) followed by exactly
  47 alpha1 tokens; otherwise the file is excluded (reason row_shape).
- Each alpha1 token must match ``\\d+`` or ``\\d+\\.0+`` and its integer value
  must be in 0..360 (some stations write north as 360, kept verbatim) or equal the NDBC missing sentinel 999; otherwise the file
  is excluded (reason token).
- 999 is preserved verbatim as the stored value 999 (no rows dropped, no
  imputation).  Files whose 999 fraction is >= MAX_MISSING_FRACTION are
  excluded (reason missing_fraction).
- Files with fewer than MIN_ROWS data rows are excluded (reason short_year).
- A retained file is emitted row-major as stored (time x 47 bands) as
  little-endian uint16, one sample per station-year.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_ndbc_swdir_wave_direction_alpha1_u16"
SERIES_ID = "swdir_alpha1_deg_u16"
YEAR = "2022"
MIN_ROWS = 1000
MAX_MISSING_FRACTION = 0.5
MISSING = 999
CANONICAL_BANDS = (
    ".0200 .0325 .0375 .0425 .0475 .0525 .0575 .0625 .0675 .0725 .0775 .0825 "
    ".0875 .0925 .1000 .1100 .1200 .1300 .1400 .1500 .1600 .1700 .1800 .1900 "
    ".2000 .2100 .2200 .2300 .2400 .2500 .2600 .2700 .2800 .2900 .3000 .3100 "
    ".3200 .3300 .3400 .3500 .3650 .3850 .4050 .4250 .4450 .4650 .4850"
).split()
NBANDS = len(CANONICAL_BANDS)
TOKEN_RE = re.compile(r"^(\d+)(?:\.0+)?$")
FILE_RE = re.compile(r"^([0-9a-z]{5})d2022\.txt\.gz$")


class Excluded(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def parse_file(path: Path) -> tuple[list[int], int]:
    """Return (row-major values, row_count) or raise Excluded."""
    values: list[int] = []
    rows = 0
    header_seen = False
    with gzip.open(path, "rt", encoding="ascii", errors="strict") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            if line.startswith("#"):
                if not header_seen:
                    toks = line[1:].split()
                    if toks[:5] != ["YY", "MM", "DD", "hh", "mm"]:
                        raise Excluded("band_layout", f"unexpected header prefix {toks[:5]}")
                    if toks[5:] != CANONICAL_BANDS:
                        raise Excluded("band_layout", f"{len(toks) - 5} bands, not the canonical 47-band layout")
                    header_seen = True
                continue
            if not header_seen:
                raise Excluded("band_layout", "data before header")
            toks = line.split()
            if len(toks) != 5 + NBANDS:
                raise Excluded("row_shape", f"line {lineno} has {len(toks) - 5} band tokens")
            if toks[0] != YEAR or not all(t.isdigit() for t in toks[1:5]):
                raise Excluded("row_shape", f"line {lineno} bad date/time {toks[:5]}")
            for t in toks[5:]:
                m = TOKEN_RE.match(t)
                if not m:
                    raise Excluded("token", f"line {lineno} malformed token {t!r}")
                v = int(m.group(1))
                if not (0 <= v <= 360 or v == MISSING):
                    raise Excluded("token", f"line {lineno} out-of-range value {v}")
                values.append(v)
            rows += 1
    if not header_seen:
        raise Excluded("band_layout", "no header")
    return values, rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--pinned", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    data_root: Path = args.data_root
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (sample_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()

    pinned = []
    for line in args.pinned.read_text().splitlines()[1:]:
        if line.strip():
            pinned.append(line.split("\t")[0])
    pinned.sort()

    rows_out = []
    excluded = []
    total_values = 0
    total_missing = 0
    for fname in pinned:
        m = FILE_RE.match(fname)
        if not m:
            raise SystemExit(f"bad pinned name {fname}")
        station = m.group(1)
        src = args.downloads / fname
        if not src.is_file():
            raise SystemExit(f"missing local download {src}; run download.sh")
        try:
            values, nrows = parse_file(src)
            if nrows < MIN_ROWS:
                raise Excluded("short_year", f"{nrows} rows < {MIN_ROWS}")
            nmiss = sum(1 for v in values if v == MISSING)
            frac = nmiss / len(values)
            if frac >= MAX_MISSING_FRACTION:
                raise Excluded("missing_fraction", f"999 fraction {frac:.4f} >= {MAX_MISSING_FRACTION}")
        except Excluded as exc:
            excluded.append({"file": fname, "reason": exc.reason, "detail": exc.detail})
            print(f"exclude {fname} {exc.reason}: {exc.detail}")
            continue
        payload = struct.pack(f"<{len(values)}H", *values)
        out = sample_dir / f"{station}_{YEAR}.bin"
        out.write_bytes(payload)
        present = [v for v in values if v != MISSING]
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "station_id": station,
            "year": int(YEAR),
            "source_file": fname,
            "rows": nrows,
            "bands": NBANDS,
            "shape": [nrows, NBANDS],
            "missing_999_count": nmiss,
            "min": min(values),
            "max": max(values),
            "min_present": min(present),
            "max_present": max(present),
            "distinct_values": len(set(values)),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        total_values += len(values)
        total_missing += nmiss
        print(f"emit {out.name} rows={nrows} values={len(values)} missing999={nmiss}")

    with index_path.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pinned_files": len(pinned),
        "emitted_samples": len(rows_out),
        "excluded_files": excluded,
        "total_values": total_values,
        "total_bytes": 2 * total_values,
        "total_missing_999": total_missing,
        "policy": {
            "min_rows": MIN_ROWS,
            "max_missing_fraction": MAX_MISSING_FRACTION,
            "missing_sentinel": MISSING,
            "bands": CANONICAL_BANDS,
        },
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(f"samples={len(rows_out)} excluded={len(excluded)} values={total_values} "
          f"bytes={2 * total_values} missing999={total_missing}")
    if not rows_out:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
