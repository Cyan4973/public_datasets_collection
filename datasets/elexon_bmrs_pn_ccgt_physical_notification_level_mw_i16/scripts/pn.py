#!/usr/bin/env python3
"""Elexon BMRS Physical Notifications (PN) of GB CCGT BM Units -> int16 samples.

One sample per BM Unit x UTC calendar year: the levelFrom of every PN segment
whose timeFrom falls in the year, in (timeFrom, timeTo) order, followed by the
levelTo of the last segment (the breakpoint level sequence of the declared
piecewise-linear schedule), as little-endian int16 MW.

Subcommands
  jobs                                  print the pinned (unit, year) jobs as TSV
  validate --file F --unit U --year Y   semantic check of one downloaded stream
                                        response (gzip or plain JSON); a plain
                                        JSON body is re-stored gzip-compressed
  build    --data-dir D --recipe-dir R  emit samples, index, build summary, gaps
  verify   --data-dir D --recipe-dir R  independent re-derivation and checks

Pure standard library.  build uses fixed-format string timestamps and
calendar.timegm; verify uses datetime.fromisoformat and struct and compares
bytes.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import datetime as dt
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "elexon_bmrs_pn_ccgt_physical_notification_level_mw_i16"
SERIES_ID = "pn_level_mw_i16"
YEARS = list(range(2017, 2026))
REQUIRED_KEYS = {"dataset", "settlementDate", "settlementPeriod", "timeFrom", "timeTo",
                 "levelFrom", "levelTo", "nationalGridBmUnit", "bmUnit"}
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")

# BM-Unit-year rules (applied identically by build and verify).
MIN_COVERAGE = 0.90      # seconds covered by the year's segments / seconds in the year
ACTIVE_ABS_MW = 5        # |level| > 5 MW counts as active (generating or ramping)
MIN_ACTIVE_SHARE = 0.50  # share of emitted levels that are active
MIN_DISTINCT = 20        # fewer distinct levels -> degenerate
MAX_MODE_SHARE = 0.80    # one level filling more than this -> plateau-degenerate
MAX_OVERLAPS = 10        # segments starting before the previous segment ends
I16_MIN, I16_MAX = -32768, 32767


def log(msg: str) -> None:
    print(msg, flush=True)


def read_sources(recipe_dir: Path) -> list[str]:
    lines = (recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header[0] != "elexon_bm_unit" or "fuel_type" not in header:
        raise SystemExit("FATAL sources.tsv header")
    fi = header.index("fuel_type")
    units = []
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split("\t")
        if f[fi] != "CCGT":
            raise SystemExit(f"FATAL sources.tsv non-CCGT row {line!r}")
        units.append(f[0])
    if len(units) != len(set(units)):
        raise SystemExit("FATAL duplicate units in sources.tsv")
    return units


def stream_path(data_root: Path, unit: str, year: int) -> Path:
    return data_root / "downloads" / DATASET_ID / "pn" / unit / f"{year}.json.gz"


def ts_epoch(text: str) -> int:
    m = TS_RE.match(text)
    if not m:
        raise ValueError(f"bad timestamp {text!r}")
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0))


def year_bounds(year: int) -> tuple[int, int]:
    return (calendar.timegm((year, 1, 1, 0, 0, 0, 0, 0, 0)),
            calendar.timegm((year + 1, 1, 1, 0, 0, 0, 0, 0, 0)))


def is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def load_records(path: Path) -> list:
    data = path.read_bytes()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return json.loads(data.decode("utf-8"))


# --------------------------------------------------------------------------
# validate (download.sh)


def cmd_validate(args) -> int:
    path = Path(args.file)
    unit, year = args.unit, int(args.year)
    raw = path.read_bytes()
    if not raw:
        log(f"INVALID {unit} {year}: empty body")
        return 1
    plain = raw[:2] != b"\x1f\x8b"
    try:
        text = (raw if plain else gzip.decompress(raw)).decode("utf-8")
    except (OSError, EOFError, UnicodeDecodeError) as exc:
        log(f"INVALID {unit} {year}: undecodable body ({exc}): {raw[:120]!r}")
        return 1
    try:
        recs = json.loads(text)
    except json.JSONDecodeError as exc:
        log(f"INVALID {unit} {year}: not JSON ({exc}): {text[:200]!r}")
        return 1
    if not isinstance(recs, list):
        log(f"INVALID {unit} {year}: JSON is not a list (error body?): {text[:300]!r}")
        return 1
    w0, w1 = year_bounds(year)
    nonint = out16 = 0
    for i, r in enumerate(recs):
        if not isinstance(r, dict) or not REQUIRED_KEYS <= set(r):
            log(f"INVALID {unit} {year}: record {i} missing keys: {r!r}")
            return 1
        if r["dataset"] != "PN" or r["bmUnit"] != unit:
            log(f"INVALID {unit} {year}: record {i} wrong dataset/unit: {r!r}")
            return 1
        try:
            tf, tt = ts_epoch(r["timeFrom"]), ts_epoch(r["timeTo"])
        except (TypeError, ValueError) as exc:
            log(f"INVALID {unit} {year}: record {i}: {exc}")
            return 1
        if tt < tf:
            log(f"INVALID {unit} {year}: record {i} timeTo before timeFrom: {r!r}")
            return 1
        if tt < w0 or tf > w1:
            log(f"INVALID {unit} {year}: record {i} outside requested window: {r!r}")
            return 1
        for k in ("levelFrom", "levelTo"):
            v = r[k]
            if not is_number(v):
                log(f"INVALID {unit} {year}: record {i} non-numeric {k}: {r!r}")
                return 1
            if v != int(v):
                nonint += 1
            elif not I16_MIN <= int(v) <= I16_MAX:
                out16 += 1
    if plain:
        tmp = path.with_name(path.name + ".gztmp")
        tmp.write_bytes(gzip.compress(raw, mtime=0))
        tmp.replace(path)
    log(f"valid {unit} {year} bytes={len(raw)} gzip={'no(recompressed)' if plain else 'yes'} "
        f"records={len(recs)} non_integer_levels={nonint} out_of_int16_levels={out16}"
        + (" EMPTY" if not recs else ""))
    return 0


# --------------------------------------------------------------------------
# build


def derive(recs: list, unit: str, year: int) -> tuple[dict, list[int], list]:
    """Return (info, values, gap_runs) for one BM-Unit-year (fast path)."""
    y0, y1 = year_bounds(year)
    seen = set()
    dups = 0
    segs = []
    for r in recs:
        tf = ts_epoch(r["timeFrom"])
        if not (y0 <= tf < y1):
            continue
        key = (r["timeFrom"], r["timeTo"], r["levelFrom"], r["levelTo"])
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        segs.append((tf, ts_epoch(r["timeTo"]), r["levelFrom"], r["levelTo"]))
    segs.sort(key=lambda s: (s[0], s[1]))
    info = {"bm_unit": unit, "year": year, "records_in_year": len(segs) + dups,
            "duplicate_records": dups, "segments": len(segs)}
    reasons = []
    if not segs:
        info.update({"included": False, "exclusion_reasons": ["no_segments"]})
        return info, [], []
    covered = 0
    gaps = []
    overlaps = disc = lost = zero_len = 0
    cursor = y0
    for i, (tf, tt, lf, lt) in enumerate(segs):
        if tf > cursor:
            gaps.append([cursor - y0, tf - cursor])
        elif i and tf < segs[i - 1][1]:
            overlaps += 1
        if tt == tf:
            zero_len += 1
        lo, hi = max(tf, cursor), min(tt, y1)
        if hi > lo:
            covered += hi - lo
        cursor = max(cursor, tt)
        if i + 1 < len(segs) and lt != segs[i + 1][2]:
            disc += 1
            if lt != lf:
                lost += 1
    if cursor < y1:
        gaps.append([cursor - y0, y1 - cursor])
    raw_values = [s[2] for s in segs] + [segs[-1][3]]
    nonint = sum(1 for v in raw_values if v != int(v))
    values = [int(v) for v in raw_values]
    n = len(values)
    counts = collections.Counter(values)
    mode_val, mode_n = counts.most_common(1)[0]
    active = sum(1 for v in values if abs(v) > ACTIVE_ABS_MW)
    info.update({
        "value_count": n,
        "coverage": round(covered / (y1 - y0), 6),
        "gap_count": len(gaps),
        "max_gap_seconds": max((g[1] for g in gaps), default=0),
        "overlapping_segments": overlaps,
        "zero_length_segments": zero_len,
        "level_discontinuities": disc,
        "dropped_sloped_end_levels": lost,
        "active_share": round(active / n, 6),
        "distinct_values": len(counts),
        "mode_value": mode_val,
        "mode_share": round(mode_n / n, 6),
        "min": min(values),
        "max": max(values),
        "first_time_from": dt.datetime.fromtimestamp(segs[0][0], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_time_to": dt.datetime.fromtimestamp(segs[-1][1], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    if nonint:
        reasons.append("non_integer_levels")
    if min(values) < I16_MIN or max(values) > I16_MAX:
        reasons.append("out_of_int16")
    if covered / (y1 - y0) < MIN_COVERAGE:
        reasons.append(f"coverage<{MIN_COVERAGE}")
    if active / n < MIN_ACTIVE_SHARE:
        reasons.append(f"active_share<{MIN_ACTIVE_SHARE}")
    if len(counts) < MIN_DISTINCT:
        reasons.append(f"distinct<{MIN_DISTINCT}")
    if mode_n / n > MAX_MODE_SHARE:
        reasons.append(f"mode_share>{MAX_MODE_SHARE}")
    if overlaps > MAX_OVERLAPS:
        reasons.append(f"overlaps>{MAX_OVERLAPS}")
    info["included"] = not reasons
    info["exclusion_reasons"] = reasons
    return info, values, gaps


def cmd_build(args) -> int:
    data_root = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    units = read_sources(recipe_dir)
    unit_years = []
    index_rows = []
    gap_rows = []
    totals = collections.Counter()
    for unit in units:
        for year in YEARS:
            path = stream_path(data_root, unit, year)
            if not path.is_file():
                raise SystemExit(f"FATAL missing download {path}")
            recs = load_records(path)
            totals["records"] += len(recs)
            info, values, gaps = derive(recs, unit, year)
            unit_years.append(info)
            log(f"{unit} {year} segs={info['segments']} cov={info.get('coverage')} "
                f"active={info.get('active_share')} distinct={info.get('distinct_values')} "
                f"mode={info.get('mode_share')} range={info.get('min')}..{info.get('max')} "
                f"gaps={info.get('gap_count')} ovl={info.get('overlapping_segments')} "
                f"-> {'KEEP' if info['included'] else 'drop ' + ','.join(info['exclusion_reasons'])}")
            if not info["included"]:
                continue
            arr = array("h", values)
            if sys.byteorder != "little":
                arr.byteswap()
            raw = arr.tobytes()
            name = f"{unit}_{year}.bin"
            (sample_dir / name).write_bytes(raw)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for k, v in info.items():
                if k not in ("included", "exclusion_reasons"):
                    row[k] = v
            index_rows.append(row)
            gap_rows.append({"sample_path": row["sample_path"], "bm_unit": unit, "year": year,
                             "year_start": f"{year}-01-01T00:00:00Z",
                             "gap_runs_offset_seconds_length_seconds": gaps})
    with open(index_dir / "samples.jsonl", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filtered_dir / "gap_layout.jsonl", "w") as fh:
        for row in gap_rows:
            fh.write(json.dumps(row) + "\n")
    reasons = collections.Counter(r for u in unit_years for r in u["exclusion_reasons"])
    summary = {
        "dataset_id": DATASET_ID,
        "units": len(units), "years": YEARS, "records_read": totals["records"],
        "rules": {"min_coverage": MIN_COVERAGE, "active_abs_mw": ACTIVE_ABS_MW,
                  "min_active_share": MIN_ACTIVE_SHARE, "min_distinct": MIN_DISTINCT,
                  "max_mode_share": MAX_MODE_SHARE, "max_overlaps": MAX_OVERLAPS},
        "exclusion_reason_counts": dict(reasons),
        "sample_count": len(index_rows),
        "kept_units": len({r["bm_unit"] for r in index_rows}),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_gaps": sum(r["gap_count"] for r in index_rows),
        "total_overlaps": sum(r["overlapping_segments"] for r in index_rows),
        "total_duplicate_records": sum(r["duplicate_records"] for r in index_rows),
        "total_level_discontinuities": sum(r["level_discontinuities"] for r in index_rows),
        "total_dropped_sloped_end_levels": sum(r["dropped_sloped_end_levels"] for r in index_rows),
        "unit_years": unit_years,
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    log(f"samples={summary['sample_count']} units={summary['kept_units']} values={summary['total_values']} "
        f"bytes={summary['total_size_bytes']} gaps={summary['total_gaps']} overlaps={summary['total_overlaps']} "
        f"dups={summary['total_duplicate_records']} discontinuities={summary['total_level_discontinuities']} "
        f"dropped_sloped_end_levels={summary['total_dropped_sloped_end_levels']} exclusions={dict(reasons)}")
    if not index_rows:
        raise SystemExit("FATAL no BM-Unit-year passed the rules")
    return 0


# --------------------------------------------------------------------------
# verify (independent path)


def parse_iso(text: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if d.utcoffset() != dt.timedelta(0):
        raise ValueError(f"non-UTC timestamp {text}")
    return d


def reference(recs: list, year: int):
    """Independent re-derivation: (values or None, rule inputs)."""
    y0 = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc)
    y1 = dt.datetime(year + 1, 1, 1, tzinfo=dt.timezone.utc)
    uniq = {}
    for r in recs:
        tf = parse_iso(r["timeFrom"])
        if y0 <= tf < y1:
            uniq[(tf, parse_iso(r["timeTo"]), r["levelFrom"], r["levelTo"])] = None
    segs = sorted(uniq, key=lambda s: (s[0], s[1]))
    if not segs:
        return None, {}
    # union of covered time inside the year
    covered = 0.0
    end = y0
    overlaps = 0
    gaps = 0
    for i, (tf, tt, _lf, _lt) in enumerate(segs):
        if i and tf < segs[i - 1][1]:
            overlaps += 1
        if tf > end:
            gaps += 1
        a, b = max(tf, end), min(tt, y1)
        if b > a:
            covered += (b - a).total_seconds()
        end = max(end, tt)
    if end < y1:
        gaps += 1
    vals = [s[2] for s in segs] + [segs[-1][3]]
    total = (y1 - y0).total_seconds()
    inputs = {"coverage": covered / total, "overlaps": overlaps, "gap_count": gaps,
              "segments": len(segs), "integral": all(float(v).is_integer() for v in vals)}
    return vals, inputs


def cmd_verify(args) -> int:
    data_root = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    errors: list[str] = []
    units = read_sources(recipe_dir)
    expected = {}
    for unit in units:
        for year in YEARS:
            path = stream_path(data_root, unit, year)
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                recs = json.load(fh)
            for r in recs:
                if r.get("dataset") != "PN" or r.get("bmUnit") != unit:
                    errors.append(f"{unit} {year}: foreign record {r!r}")
                    break
            vals, inp = reference(recs, year)
            if vals is None:
                continue
            ok = inp["integral"] and inp["coverage"] >= MIN_COVERAGE and inp["overlaps"] <= MAX_OVERLAPS
            if ok:
                ivals = [int(v) for v in vals]
                n = len(ivals)
                ok = (all(I16_MIN <= v <= I16_MAX for v in ivals)
                      and sum(1 for v in ivals if v > ACTIVE_ABS_MW or v < -ACTIVE_ABS_MW) / n >= MIN_ACTIVE_SHARE
                      and len(set(ivals)) >= MIN_DISTINCT
                      and max(ivals.count(v) for v in set(ivals)) / n <= MAX_MODE_SHARE)
            if ok:
                expected[f"samples/{DATASET_ID}/{SERIES_ID}/{unit}_{year}.bin"] = (ivals, inp)

    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    seen = set()
    hashes = {}
    total_bytes = 0
    total_values = 0
    for row in rows:
        sp = row["sample_path"]
        if sp in seen:
            errors.append(f"duplicate index row {sp}")
        seen.add(sp)
        if sp not in expected:
            errors.append(f"indexed sample {sp} does not pass the BM-Unit-year rules")
            continue
        ivals, inp = expected[sp]
        raw = (data_root / sp).read_bytes()
        ref = struct.pack(f"<{len(ivals)}h", *ivals)
        if raw != ref:
            errors.append(f"{sp}: bytes differ from independent re-derivation")
        stored = [x[0] for x in struct.iter_unpack("<h", raw)]
        cnt = collections.Counter(stored)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(raw), "value_count": len(stored),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": min(stored), "max": max(stored), "distinct_values": len(cnt),
            "segments": inp["segments"], "gap_count": inp["gap_count"],
            "overlapping_segments": inp["overlaps"],
            "coverage": round(inp["coverage"], 6),
            "mode_share": round(cnt.most_common(1)[0][1] / len(stored), 6),
        }
        for k, want in checks.items():
            if row.get(k) != want:
                errors.append(f"{sp}: index {k}={row.get(k)!r} expected {want!r}")
        if len(stored) < 1000 or max(stored) == min(stored) or len(cnt) < MIN_DISTINCT:
            errors.append(f"{sp}: degenerate (n={len(stored)} distinct={len(cnt)})")
        h = checks["sha256"]
        if h in hashes:
            errors.append(f"{sp}: byte-identical to {hashes[h]}")
        hashes[h] = sp
        total_bytes += len(raw)
        total_values += len(stored)
    missing = sorted(set(expected) - seen)
    if missing:
        errors.append(f"BM-Unit-years passing the rules but not indexed: {missing}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}"
               for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin")}
    if on_disk != seen:
        errors.append(f"sample files not matching index: {sorted(on_disk ^ seen)[:10]}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in manifest["series"]:
        if s["id"] == SERIES_ID:
            if s["sample_count"] != len(rows):
                errors.append(f"manifest sample_count {s['sample_count']} != realized {len(rows)}")
            if s["total_size_bytes"] != total_bytes:
                errors.append(f"manifest total_size_bytes {s['total_size_bytes']} != realized {total_bytes}")
    for e in errors:
        log("ERROR " + e)
    log(f"verify samples={len(rows)} values={total_values} bytes={total_bytes} errors={len(errors)}")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("jobs")
    j.add_argument("--recipe-dir", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--unit", required=True)
    v.add_argument("--year", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--data-dir", required=True)
        b.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "jobs":
        for unit in read_sources(Path(args.recipe_dir)):
            for year in YEARS:
                print(f"{unit}\t{year}")
        return 0
    return {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
