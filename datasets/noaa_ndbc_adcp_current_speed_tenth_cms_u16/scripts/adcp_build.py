#!/usr/bin/env python3
"""Build NDBC historical ADCP current-speed samples (uint16 tenths of cm/s).

Policy (mirrored independently in adcp_verify.py):
- Header = first non-empty line, optionally prefixed by '#'.  Its leading
  date/time names must be ``YY|YYYY MM DD hh|HH [mm]`` (4 or 5 columns, the
  pre-2005 files have no minute column), followed by DEPnn DIRnn SPDnn
  triplets with nn = 1..H in order.  Otherwise the file is excluded
  (reason header).  Further '#' lines (units) are skipped.
- Every data row holds the date/time columns followed by a whole number of
  DEP/DIR/SPD triplets.  The number of bins is taken from the row length,
  (len - ntime) / 3, NOT from the header (rows often hold fewer bins than the
  header lists).  A row whose remainder is not a multiple of 3, or whose
  date/time tokens are not all digits, excludes the file (reason row_shape).
- Point-meter rows: a row with exactly ONE DEP/DIR/SPD triplet is a
  single-depth point current-meter record, not an ADCP profile.  It is
  dropped whole right after the row_shape check (its tokens are not
  validated, its speed slot is not counted as missing) and counted in
  point_rows_dropped.  Rows with >= 2 triplets are profile rows and kept.
  A file with no profile rows is excluded (reason point_meter).
- Triplet cross-check: DIR must be an integer token 0..360 or the missing
  forms 999 / 999.0 / MM, and DEP a non-negative decimal or MM / 999 / 999.0,
  else the file is excluded (reason triplet).
- SPD: the NDBC missing forms 999, 999.0 and MM are dropped.  Any other token
  must match ``\\d+`` or ``\\d+\\.\\d`` (non-negative, on the 0.1 cm/s
  lattice); the stored value is the exact integer number of tenths
  (int part * 10 + tenths digit) and must be <= 65535.  A malformed or
  out-of-range token excludes the file (reason speed_token).
- Then, in this order: files with fewer than MIN_VALID valid speeds are
  excluded (reason short_record); files whose kept speeds are all multiples
  of 10 (whole cm/s only, an older 1 cm/s processing chain) are excluded
  (reason coarse_lattice); files in which EVERY kept speed v (tenths of
  cm/s) equals floor(10*sqrt(a^2+b^2) + 0.5) for some integers a, b >= 0
  (speed computed from integer cm/s velocity components, a different
  processing chain and value lattice) are excluded (reason
  component_lattice); files whose valid speeds take fewer than
  MIN_DISTINCT (16) distinct values are excluded (reason degenerate).
- Regime split by bin spacing: spacing = lower median, over all kept profile
  rows, of |round(DEP_{b+1}*10) - round(DEP_b*10)| for adjacent bins b, b+1
  of the same row whose DEP tokens are both present and differ (taken from
  DEP whether or not SPD is missing; rows may list bins shallow-to-deep or
  deep-to-shallow).  A file with no such step is excluded (reason
  bin_spacing); a file with spacing > SPACING_SPLIT_DM (60 dm = 6 m) is a
  long-range ADCP (realized 8-48 m bins) and is excluded (reason
  coarse_bins).  Only the fine-bin regime (high-frequency shelf / lake
  ADCPs, realized 0.5-4 m bins) is emitted: mixing both regimes in one
  series reads as redundant under Strict v2, and as two series they are
  sibling clones.
- A retained file is emitted as one sample: all valid speeds in row order
  (time-major) and bin order inside each row (bin-minor).  The auxiliary
  depth series holds, for each emitted speed, the DEP of its bin in
  decimetres (round(dep * 10)), or 65535 when DEP is missing or > 6553.4 m.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "noaa_ndbc_adcp_current_speed_tenth_cms_u16"
SERIES_FINE = "adcp_current_speed_fine_bins_tenth_cms_u16"
SPACING_SPLIT_DM = 60
SERIES_DEP = "adcp_bin_depth_dm_u16"
MIN_VALID = 1000
MIN_DISTINCT = 16
SPD_MISSING = {"999", "999.0", "MM"}
DIR_MISSING = {"999", "999.0", "MM"}
DEP_MISSING = {"999", "999.0", "MM"}
DEP_AUX_MISSING = 65535
SPD_RE = re.compile(r"^(\d+)(?:\.(\d))?$")
DIR_RE = re.compile(r"^(\d+)$")
DEP_RE = re.compile(r"^\d+(?:\.\d+)?$")
FILE_RE = re.compile(r"^([0-9a-z]{5})a(\d{4})\.txt\.gz$")
TIME_NAMES_5 = (("YY", "YYYY"), ("MM",), ("DD",), ("hh", "HH"), ("mm",))


_COMPONENT_CACHE: dict[int, bool] = {0: True}


def _sum_two_squares(n: int) -> bool:
    for a in range(math.isqrt(n) + 1):
        b2 = n - a * a
        r = math.isqrt(b2)
        if r * r == b2:
            return True
    return False


def on_component_lattice(v: int) -> bool:
    """True iff v == floor(10*sqrt(a^2+b^2) + 0.5) for integers a, b >= 0.

    Exact: v qualifies iff some n in [ceil((2v-1)^2/400), ceil((2v+1)^2/400) - 1]
    is a sum of two squares ((2v+1)^2 is odd, so no ties at the boundary).
    """
    hit = _COMPONENT_CACHE.get(v)
    if hit is None:
        lo = -(-(2 * v - 1) ** 2 // 400)
        hi = -(-(2 * v + 1) ** 2 // 400) - 1
        hit = any(_sum_two_squares(n) for n in range(lo, hi + 1))
        _COMPONENT_CACHE[v] = hit
    return hit


class Excluded(Exception):
    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def parse_header(line: str) -> tuple[int, int]:
    toks = line.lstrip("#").split()
    if "DEP01" not in toks:
        raise Excluded("header", "no DEP01 column")
    ntime = toks.index("DEP01")
    if ntime not in (4, 5):
        raise Excluded("header", f"{ntime} date/time columns")
    for tok, allowed in zip(toks[:ntime], TIME_NAMES_5):
        if tok not in allowed:
            raise Excluded("header", f"unexpected date/time column {tok!r}")
    rest = toks[ntime:]
    if len(rest) % 3:
        raise Excluded("header", "header columns are not DEP/DIR/SPD triplets")
    nbins = len(rest) // 3
    for i in range(nbins):
        want = [f"DEP{i + 1:02d}", f"DIR{i + 1:02d}", f"SPD{i + 1:02d}"]
        if rest[3 * i:3 * i + 3] != want:
            raise Excluded("header", f"triplet {i + 1} is {rest[3 * i:3 * i + 3]}")
    return ntime, nbins


def parse_file(path: Path) -> dict:
    speeds: list[int] = []
    depths: list[int] = []
    ntime = header_bins = None
    rows = missing = off_year = max_row_bins = point_rows = 0
    steps: list[int] = []
    year = FILE_RE.match(path.name).group(2)
    with gzip.open(path, "rt", encoding="ascii", errors="strict") as fh:
        for lineno, line in enumerate(fh, 1):
            if not line.strip():
                continue
            if ntime is None:
                ntime, header_bins = parse_header(line)
                continue
            if line.startswith("#"):
                continue
            toks = line.split()
            rem = len(toks) - ntime
            if rem < 0 or rem % 3 or not all(t.isdigit() for t in toks[:ntime]):
                raise Excluded("row_shape", f"line {lineno}: {len(toks)} tokens")
            nb = rem // 3
            if nb == 1:
                point_rows += 1
                continue
            if toks[0] != year:
                off_year += 1
            max_row_bins = max(max_row_bins, nb)
            rows += 1
            prev_dm = None
            for b in range(nb):
                dep, dr, sp = toks[ntime + 3 * b:ntime + 3 * b + 3]
                if dr not in DIR_MISSING:
                    m = DIR_RE.match(dr)
                    if not m or int(m.group(1)) > 360:
                        raise Excluded("triplet", f"line {lineno} bin {b + 1}: DIR {dr!r}")
                if dep not in DEP_MISSING and not DEP_RE.match(dep):
                    raise Excluded("triplet", f"line {lineno} bin {b + 1}: DEP {dep!r}")
                cur_dm = None if dep in DEP_MISSING else round(float(dep) * 10)
                if prev_dm is not None and cur_dm is not None and cur_dm != prev_dm:
                    steps.append(abs(cur_dm - prev_dm))
                prev_dm = cur_dm
                if sp in SPD_MISSING:
                    missing += 1
                    continue
                m = SPD_RE.match(sp)
                if not m:
                    raise Excluded("speed_token", f"line {lineno} bin {b + 1}: SPD {sp!r}")
                v = int(m.group(1)) * 10 + (int(m.group(2)) if m.group(2) else 0)
                if v > 65535:
                    raise Excluded("speed_token", f"line {lineno} bin {b + 1}: SPD {sp!r} > 6553.5")
                speeds.append(v)
                if dep in DEP_MISSING:
                    depths.append(DEP_AUX_MISSING)
                else:
                    d = round(float(dep) * 10)
                    depths.append(d if d < DEP_AUX_MISSING else DEP_AUX_MISSING)
    if ntime is None:
        raise Excluded("header", "empty file")
    if rows == 0:
        raise Excluded("point_meter", f"no profile rows ({point_rows} single-triplet rows dropped)")
    return {
        "speeds": speeds, "depths": depths, "rows": rows, "missing": missing,
        "off_year_rows": off_year, "time_columns": ntime, "header_bins": header_bins,
        "max_row_bins": max_row_bins, "point_rows": point_rows, "steps": steps,
    }


def index_row(data_root: Path, out: Path, series: str, payload: bytes, n: int, extra: dict) -> dict:
    row = {
        "dataset_id": DATASET_ID,
        "series_id": series,
        "sample_path": str(out.relative_to(data_root)),
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": len(payload),
        "value_count": n,
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    row.update(extra)
    return row


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--pinned", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    data_root: Path = args.data_root
    spd_dir = data_root / "samples" / DATASET_ID / SERIES_FINE
    dep_dir = data_root / "samples" / DATASET_ID / SERIES_DEP
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for old in (data_root / "samples" / DATASET_ID).glob("*/*.bin"):
        old.unlink()
    for p in (spd_dir, dep_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)

    pinned = sorted(l.split("\t")[0] for l in args.pinned.read_text().splitlines()[1:] if l.strip())
    index_rows: list[dict] = []
    excluded: list[dict] = []
    tot_values = tot_missing = tot_point = 0
    per_series: dict[str, int] = {}
    for fname in pinned:
        m = FILE_RE.match(fname)
        if not m:
            raise SystemExit(f"bad pinned name {fname}")
        station, year = m.group(1), int(m.group(2))
        src = args.downloads / fname
        if not src.is_file():
            raise SystemExit(f"missing local download {src}; run download.sh")
        try:
            r = parse_file(src)
            if len(r["speeds"]) < MIN_VALID:
                raise Excluded("short_record", f"{len(r['speeds'])} valid speeds < {MIN_VALID}")
            if all(v % 10 == 0 for v in r["speeds"]):
                raise Excluded("coarse_lattice", "all kept speeds are whole cm/s")
            if all(on_component_lattice(v) for v in r["speeds"]):
                raise Excluded("component_lattice",
                               "all kept speeds are round(10*sqrt(a^2+b^2)) of integer cm/s components")
            if len(set(r["speeds"])) < MIN_DISTINCT:
                raise Excluded("degenerate", f"fewer than {MIN_DISTINCT} distinct speeds")
            diffs = sorted(r["steps"])
            if not diffs:
                raise Excluded("bin_spacing", "no adjacent-bin depth step in any profile row")
            spacing = diffs[(len(diffs) - 1) // 2]
            if spacing > SPACING_SPLIT_DM:
                raise Excluded("coarse_bins", f"bin spacing {spacing} dm > {SPACING_SPLIT_DM} dm")
        except Excluded as exc:
            excluded.append({"file": fname, "reason": exc.reason, "detail": exc.detail})
            print(f"exclude {fname} {exc.reason}: {exc.detail}")
            continue
        stem = fname[:-len(".txt.gz")]
        sp, dp = r["speeds"], r["depths"]
        n = len(sp)
        spd_payload = struct.pack(f"<{n}H", *sp)
        dep_payload = struct.pack(f"<{n}H", *dp)
        series = SERIES_FINE
        spd_out = spd_dir / f"{stem}.bin"
        dep_out = dep_dir / f"{stem}.bin"
        spd_out.write_bytes(spd_payload)
        dep_out.write_bytes(dep_payload)
        common = {
            "station_id": station, "year": year, "source_file": fname,
            "rows": r["rows"], "time_columns": r["time_columns"],
            "header_bins": r["header_bins"], "max_row_bins": r["max_row_bins"],
            "missing_speed_slots": r["missing"], "off_year_rows": r["off_year_rows"],
            "point_rows_dropped": r["point_rows"], "bin_spacing_dm": spacing,
        }
        index_rows.append(index_row(data_root, spd_out, series, spd_payload, n, {
            **common, "role": "primary", "min": min(sp), "max": max(sp),
            "distinct_values": len(set(sp)),
            "frac_above_255": round(sum(1 for v in sp if v > 255) / n, 6),
        }))
        present_d = [d for d in dp if d != DEP_AUX_MISSING]
        index_rows.append(index_row(data_root, dep_out, SERIES_DEP, dep_payload, n, {
            **common, "role": "auxiliary", "min": min(dp), "max": max(dp),
            "missing_depth_count": n - len(present_d),
        }))
        tot_values += n
        tot_missing += r["missing"]
        tot_point += r["point_rows"]
        per_series[series] = per_series.get(series, 0) + 1
        print(f"emit {stem} {series} spacing={spacing} rows={r['rows']} speeds={n} missing={r['missing']} "
              f"max={max(sp)} bins={r['max_row_bins']}/{r['header_bins']} point_rows={r['point_rows']}")

    with index_path.open("w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    reasons: dict[str, int] = {}
    for e in excluded:
        reasons[e["reason"]] = reasons.get(e["reason"], 0) + 1
    n_samples = len(index_rows) // 2
    stats = {
        "dataset_id": DATASET_ID,
        "pinned_files": len(pinned),
        "emitted_samples": n_samples,
        "excluded_count_by_reason": reasons,
        "excluded_files": excluded,
        "total_values": tot_values,
        "primary_bytes": 2 * tot_values,
        "dropped_missing_speed_slots": tot_missing,
        "dropped_point_rows": tot_point,
        "samples_by_series": per_series,
        "stations": len({row["station_id"] for row in index_rows}),
        "policy": {"min_valid": MIN_VALID, "spd_missing": sorted(SPD_MISSING),
                   "dep_aux_missing": DEP_AUX_MISSING,
                   "spacing_split_dm": SPACING_SPLIT_DM},
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n")
    print(f"samples={n_samples} excluded={len(excluded)} {reasons} values={tot_values} "
          f"primary_bytes={2 * tot_values} by_series={per_series} dropped_missing={tot_missing} dropped_point_rows={tot_point} stations={stats['stations']}")
    if not n_samples:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
