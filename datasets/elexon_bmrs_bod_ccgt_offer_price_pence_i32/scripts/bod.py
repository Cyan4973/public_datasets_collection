#!/usr/bin/env python3
"""Elexon BMRS Bid-Offer Data (BOD) of GB CCGT BM Units -> int32 price samples.

One sample per BM Unit x UTC calendar year and per price stream:
  offer_price_pence_i32  offer price of every bid-offer pair record
  bid_price_pence_i32    bid price of the same records
Records with timeFrom in the year, exact duplicates dropped, ordered by
(timeFrom, pairId) (each settlement period's pair ladder in ascending pairId),
prices written as exact signed integer pence (GBP/MWh * 100) little-endian int32.

Subcommands
  jobs                                  print the pinned (unit, year) jobs as TSV
  validate --file F --unit U --year Y   semantic check of one downloaded stream
                                        response (gzip or plain JSON); a plain
                                        JSON body is re-stored gzip-compressed
  selftest                              synthetic check of derive()/reference()
  build    --data-dir D --recipe-dir R  emit samples, index, build summary, layout
  verify   --data-dir D --recipe-dir R  independent re-derivation and checks

Pure standard library.  build uses fixed-format string timestamps,
calendar.timegm and round(x*100) after a 1e-6 lattice check; verify uses
gzip.open/json.load, datetime.fromisoformat, decimal.Decimal(repr(x))*100 and
struct, and compares bytes.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import datetime as dt
import decimal
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "elexon_bmrs_bod_ccgt_offer_price_pence_i32"
SERIES = {"offer": "offer_price_pence_i32", "bid": "bid_price_pence_i32"}
YEARS = list(range(2017, 2026))
REQUIRED_KEYS = {"dataset", "settlementDate", "settlementPeriod", "timeFrom", "timeTo",
                 "levelFrom", "levelTo", "pairId", "offer", "bid", "nationalGridBmUnit", "bmUnit"}
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")

# Unit-year rules (applied identically by build and verify).
MIN_COVERAGE = 0.90      # seconds covered by the year's pair records / seconds in the year
MAX_CONFLICTS = 0        # (timeFrom, pairId) keys with differing records after exact dedupe
# Per-series rules.
MIN_DISTINCT = 10        # fewer distinct prices -> flat/mothballed submission regime
MAX_MODE_SHARE = 0.80    # one price filling more than this -> near-constant sample
LATTICE_TOL = 1e-6
BOUNDARY_PENCE = 999900  # +/-9999 GBP/MWh boundary prices (real submitted values, kept)
I32_MIN, I32_MAX = -(2 ** 31), 2 ** 31 - 1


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
    return data_root / "downloads" / DATASET_ID / "bod" / unit / f"{year}.json.gz"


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


def to_pence(v) -> int | None:
    """Exact pence of a 2-decimal GBP/MWh JSON number, or None if off-lattice."""
    p = round(v * 100)
    if abs(v * 100 - p) >= LATTICE_TOL:
        return None
    return int(p)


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
    off_lattice = 0
    for i, r in enumerate(recs):
        if not isinstance(r, dict) or not REQUIRED_KEYS <= set(r):
            log(f"INVALID {unit} {year}: record {i} missing keys: {r!r}")
            return 1
        if r["dataset"] != "BOD" or r["bmUnit"] != unit:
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
        if not isinstance(r["pairId"], int) or isinstance(r["pairId"], bool):
            log(f"INVALID {unit} {year}: record {i} non-integer pairId: {r!r}")
            return 1
        for k in ("offer", "bid"):
            if not is_number(r[k]):
                log(f"INVALID {unit} {year}: record {i} non-numeric {k}: {r!r}")
                return 1
            if to_pence(r[k]) is None:
                off_lattice += 1
    if plain:
        tmp = path.with_name(path.name + ".gztmp")
        tmp.write_bytes(gzip.compress(raw, mtime=0))
        tmp.replace(path)
    log(f"valid {unit} {year} bytes={len(raw)} gzip={'no(recompressed)' if plain else 'yes'} "
        f"records={len(recs)} off_lattice_prices={off_lattice}" + (" EMPTY" if not recs else ""))
    return 0


# --------------------------------------------------------------------------
# build


def series_stats(values: list[int]) -> dict:
    counts = collections.Counter(values)
    mode_val, mode_n = counts.most_common(1)[0]
    n = len(values)
    return {
        "value_count": n,
        "distinct_values": len(counts),
        "mode_value": mode_val,
        "mode_share": round(mode_n / n, 6),
        "min": min(values),
        "max": max(values),
        "boundary_pos_count": counts.get(BOUNDARY_PENCE, 0),
        "boundary_neg_count": counts.get(-BOUNDARY_PENCE, 0),
        "value_changes": sum(1 for a, b in zip(values, values[1:]) if a != b),
    }


def series_reasons(st: dict) -> list[str]:
    reasons = []
    if st["distinct_values"] < MIN_DISTINCT:
        reasons.append(f"distinct<{MIN_DISTINCT}")
    if st["mode_share"] > MAX_MODE_SHARE:
        reasons.append(f"mode_share>{MAX_MODE_SHARE}")
    if st["min"] < I32_MIN or st["max"] > I32_MAX:
        reasons.append("out_of_int32")
    return reasons


def derive(recs: list, unit: str, year: int) -> tuple[dict, dict, dict]:
    """Return (unit_year_info, {stream: values}, layout) for one BM-Unit-year."""
    y0, y1 = year_bounds(year)
    seen = set()
    dups = 0
    rows = []
    for r in recs:
        tf = ts_epoch(r["timeFrom"])
        if not (y0 <= tf < y1):
            continue
        key = (r["timeFrom"], r["timeTo"], r["pairId"], r["levelFrom"], r["levelTo"], r["offer"], r["bid"])
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        rows.append((tf, r["pairId"], ts_epoch(r["timeTo"]), r["offer"], r["bid"]))
    rows.sort(key=lambda s: (s[0], s[1]))
    info = {"bm_unit": unit, "year": year, "records_in_year": len(rows) + dups,
            "duplicate_records": dups, "records": len(rows)}
    if not rows:
        info.update({"included": False, "exclusion_reasons": ["no_records"], "series": {}})
        return info, {}, {}
    keys = collections.Counter((s[0], s[1]) for s in rows)
    conflicts = sum(1 for v in keys.values() if v > 1)
    covered = 0
    gaps = []
    cursor = y0
    for tf, _pid, tt, _o, _b in rows:
        if tf > cursor:
            gaps.append([cursor - y0, tf - cursor])
        lo, hi = max(tf, cursor), min(tt, y1)
        if hi > lo:
            covered += hi - lo
        cursor = max(cursor, tt)
    if cursor < y1:
        gaps.append([cursor - y0, y1 - cursor])
    # pairs per period, run-length encoded (lets a reader recover period boundaries)
    per_period = collections.Counter(s[0] for s in rows)
    rle = []
    for tf in sorted(per_period):
        c = per_period[tf]
        if rle and rle[-1][0] == c:
            rle[-1][1] += 1
        else:
            rle.append([c, 1])
    streams = {}
    off_lattice = 0
    for name, col in (("offer", 3), ("bid", 4)):
        vals = []
        for s in rows:
            p = to_pence(s[col])
            if p is None:
                off_lattice += 1
                p = 0
            vals.append(p)
        streams[name] = vals
    reasons = []
    if off_lattice:
        reasons.append("off_lattice_prices")
    if conflicts > MAX_CONFLICTS:
        reasons.append("conflicting_pair_keys")
    if covered / (y1 - y0) < MIN_COVERAGE:
        reasons.append(f"coverage<{MIN_COVERAGE}")
    info.update({
        "periods": len(per_period),
        "pair_ids": sorted({s[1] for s in rows}),
        "coverage": round(covered / (y1 - y0), 6),
        "gap_count": len(gaps),
        "max_gap_seconds": max((g[1] for g in gaps), default=0),
        "conflicting_pair_keys": conflicts,
        "off_lattice_prices": off_lattice,
        "first_time_from": dt.datetime.fromtimestamp(rows[0][0], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "last_time_to": dt.datetime.fromtimestamp(rows[-1][2], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    info["included"] = not reasons
    info["exclusion_reasons"] = reasons
    info["series"] = {}
    for name, vals in streams.items():
        st = series_stats(vals)
        sr = series_reasons(st)
        st["included"] = not reasons and not sr
        st["exclusion_reasons"] = sr
        info["series"][name] = st
    layout = {"gap_runs_offset_seconds_length_seconds": gaps, "pairs_per_period_rle": rle}
    return info, streams, layout


def cmd_build(args) -> int:
    data_root = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    sample_dirs = {k: data_root / "samples" / DATASET_ID / sid for k, sid in SERIES.items()}
    for d in (index_dir, filtered_dir, *sample_dirs.values()):
        d.mkdir(parents=True, exist_ok=True)
    for d in sample_dirs.values():
        for old in d.glob("*.bin"):
            old.unlink()
    units = read_sources(recipe_dir)
    unit_years = []
    index_rows = []
    layout_rows = []
    records_read = 0
    for unit in units:
        for year in YEARS:
            path = stream_path(data_root, unit, year)
            if not path.is_file():
                raise SystemExit(f"FATAL missing download {path}")
            recs = load_records(path)
            records_read += len(recs)
            info, streams, layout = derive(recs, unit, year)
            unit_years.append(info)
            so, sb = info["series"].get("offer", {}), info["series"].get("bid", {})
            log(f"{unit} {year} recs={info['records']} cov={info.get('coverage')} "
                f"offer[d={so.get('distinct_values')} m={so.get('mode_share')} "
                f"{'KEEP' if so.get('included') else 'drop'}] "
                f"bid[d={sb.get('distinct_values')} m={sb.get('mode_share')} "
                f"{'KEEP' if sb.get('included') else 'drop'}] "
                f"unit_year={'ok' if info['included'] else ','.join(info['exclusion_reasons'])}")
            kept_any = False
            for name, sid in SERIES.items():
                st = info["series"].get(name)
                if not st or not st["included"]:
                    continue
                kept_any = True
                arr = array("i", streams[name])
                if arr.itemsize != 4:
                    raise SystemExit("FATAL array('i') is not 32-bit on this platform")
                if sys.byteorder != "little":
                    arr.byteswap()
                raw = arr.tobytes()
                fname = f"{unit}_{year}.bin"
                (sample_dirs[name] / fname).write_bytes(raw)
                # min/max from the stored int32 (identical to the int values here)
                stored = struct.unpack(f"<{len(arr)}i", raw)
                row = {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": f"samples/{DATASET_ID}/{sid}/{fname}",
                    "numeric_kind": "int",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "bm_unit": unit,
                    "year": year,
                }
                for k in ("records", "duplicate_records", "periods", "pair_ids", "coverage", "gap_count",
                          "max_gap_seconds", "first_time_from", "last_time_to"):
                    row[k] = info[k]
                for k, v in st.items():
                    if k not in ("included", "exclusion_reasons"):
                        row[k] = v
                row["min"], row["max"] = min(stored), max(stored)
                index_rows.append(row)
            if kept_any:
                layout_rows.append({"bm_unit": unit, "year": year, "year_start": f"{year}-01-01T00:00:00Z",
                                    "order": "timeFrom, pairId", **layout})
    with open(index_dir / "samples.jsonl", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filtered_dir / "period_layout.jsonl", "w") as fh:
        for row in layout_rows:
            fh.write(json.dumps(row) + "\n")
    reasons = collections.Counter(r for u in unit_years for r in u["exclusion_reasons"])
    per_series = {}
    for name, sid in SERIES.items():
        rows = [r for r in index_rows if r["series_id"] == sid]
        per_series[sid] = {
            "sample_count": len(rows),
            "kept_units": len({r["bm_unit"] for r in rows}),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
            "total_values": sum(r["value_count"] for r in rows),
            "boundary_values": sum(r["boundary_pos_count"] + r["boundary_neg_count"] for r in rows),
            "exclusion_reason_counts": dict(collections.Counter(
                x for u in unit_years if u["included"] for x in u["series"][name]["exclusion_reasons"])),
            "samples_per_year": dict(collections.Counter(str(r["year"]) for r in rows)),
        }
    summary = {
        "dataset_id": DATASET_ID,
        "units": len(units), "years": YEARS, "records_read": records_read,
        "rules": {"min_coverage": MIN_COVERAGE, "max_conflicting_pair_keys": MAX_CONFLICTS,
                  "min_distinct": MIN_DISTINCT, "max_mode_share": MAX_MODE_SHARE,
                  "lattice_tol": LATTICE_TOL},
        "unit_year_exclusion_reason_counts": dict(reasons),
        "unit_years_passing_common_rules": sum(1 for u in unit_years if u["included"]),
        "series": per_series,
        "total_duplicate_records": sum(u["duplicate_records"] for u in unit_years),
        "total_conflicting_pair_keys": sum(u.get("conflicting_pair_keys", 0) for u in unit_years),
        "unit_years": unit_years,
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    for sid, ps in per_series.items():
        log(f"{sid}: samples={ps['sample_count']} units={ps['kept_units']} values={ps['total_values']} "
            f"bytes={ps['total_size_bytes']} boundary={ps['boundary_values']} "
            f"series_exclusions={ps['exclusion_reason_counts']}")
    log(f"unit_year_exclusions={dict(reasons)} dups={summary['total_duplicate_records']} "
        f"conflicts={summary['total_conflicting_pair_keys']}")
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


def dec_pence(v) -> int | None:
    q = decimal.Decimal(repr(float(v))) * 100
    if q != q.to_integral_value():
        return None
    return int(q)


def reference(recs: list, year: int):
    """Independent re-derivation: ({stream: values} or None, unit-year inputs)."""
    y0 = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc)
    y1 = dt.datetime(year + 1, 1, 1, tzinfo=dt.timezone.utc)
    uniq = {}
    for r in recs:
        tf = parse_iso(r["timeFrom"])
        if y0 <= tf < y1:
            uniq[(tf, r["pairId"], parse_iso(r["timeTo"]), r["levelFrom"], r["levelTo"],
                  r["offer"], r["bid"])] = None
    recs_u = sorted(uniq, key=lambda s: (s[0], s[1]))
    if not recs_u:
        return None, {}
    keyset = {}
    conflicts = set()
    for s in recs_u:
        k = (s[0], s[1])
        if k in keyset:
            conflicts.add(k)
        keyset[k] = 1
    covered = 0.0
    end = y0
    gaps = 0
    for tf, _pid, tt, *_ in recs_u:
        if tf > end:
            gaps += 1
        a, b = max(tf, end), min(tt, y1)
        if b > a:
            covered += (b - a).total_seconds()
        end = max(end, tt)
    if end < y1:
        gaps += 1
    offer = [dec_pence(s[5]) for s in recs_u]
    bid = [dec_pence(s[6]) for s in recs_u]
    total = (y1 - y0).total_seconds()
    inputs = {"coverage": covered / total, "gap_count": gaps, "records": len(recs_u),
              "conflicts": len(conflicts), "periods": len({s[0] for s in recs_u}),
              "lattice": None not in offer and None not in bid}
    return {"offer": offer, "bid": bid}, inputs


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
                if r.get("dataset") != "BOD" or r.get("bmUnit") != unit:
                    errors.append(f"{unit} {year}: foreign record {r!r}")
                    break
            streams, inp = reference(recs, year)
            if streams is None:
                continue
            if not (inp["lattice"] and inp["conflicts"] <= MAX_CONFLICTS and inp["coverage"] >= MIN_COVERAGE):
                continue
            for name, sid in SERIES.items():
                v = streams[name]
                n = len(v)
                cnt = collections.Counter(v)
                if (len(cnt) >= MIN_DISTINCT and max(cnt.values()) / n <= MAX_MODE_SHARE
                        and all(I32_MIN <= x <= I32_MAX for x in (min(v), max(v)))):
                    expected[f"samples/{DATASET_ID}/{sid}/{unit}_{year}.bin"] = (v, inp)

    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    seen = set()
    hashes = {}
    totals = collections.Counter()
    counts = collections.Counter()
    for row in rows:
        sp = row["sample_path"]
        sid = row["series_id"]
        if sid not in SERIES.values():
            errors.append(f"{sp}: unknown series {sid}")
            continue
        if sp in seen:
            errors.append(f"duplicate index row {sp}")
        seen.add(sp)
        if sp not in expected:
            errors.append(f"indexed sample {sp} does not pass the BM-Unit-year rules")
            continue
        vals, inp = expected[sp]
        raw = (data_root / sp).read_bytes()
        if raw != struct.pack(f"<{len(vals)}i", *vals):
            errors.append(f"{sp}: bytes differ from independent re-derivation")
        stored = [x[0] for x in struct.iter_unpack("<i", raw)]
        cnt = collections.Counter(stored)
        checks = {
            "dataset_id": DATASET_ID, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(raw), "value_count": len(stored),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": min(stored), "max": max(stored), "distinct_values": len(cnt),
            "records": inp["records"], "periods": inp["periods"], "gap_count": inp["gap_count"],
            "coverage": round(inp["coverage"], 6),
            "mode_share": round(cnt.most_common(1)[0][1] / len(stored), 6),
            "boundary_pos_count": cnt.get(BOUNDARY_PENCE, 0),
            "boundary_neg_count": cnt.get(-BOUNDARY_PENCE, 0),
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
        totals[sid] += len(raw)
        counts[sid] += 1
    missing = sorted(set(expected) - seen)
    if missing:
        errors.append(f"samples passing the rules but not indexed: {missing[:20]} (n={len(missing)})")
    on_disk = set()
    for sid in SERIES.values():
        on_disk |= {f"samples/{DATASET_ID}/{sid}/{p.name}"
                    for p in (data_root / "samples" / DATASET_ID / sid).glob("*.bin")}
    if on_disk != seen:
        errors.append(f"sample files not matching index: {sorted(on_disk ^ seen)[:10]}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    declared = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES.values():
        s = declared.get(sid)
        if s is None:
            errors.append(f"manifest does not declare series {sid}")
            continue
        if s["sample_count"] != counts[sid]:
            errors.append(f"manifest {sid} sample_count {s['sample_count']} != realized {counts[sid]}")
        if s["total_size_bytes"] != totals[sid]:
            errors.append(f"manifest {sid} total_size_bytes {s['total_size_bytes']} != realized {totals[sid]}")
    for e in errors:
        log("ERROR " + e)
    log(f"verify " + " ".join(f"{sid}: samples={counts[sid]} bytes={totals[sid]}" for sid in SERIES.values())
        + f" errors={len(errors)}")
    return 1 if errors else 0


# --------------------------------------------------------------------------
# selftest (synthetic)


def cmd_selftest(_args) -> int:
    def rec(tf, pid, offer, bid, unit="T_X-1"):
        a = dt.datetime.fromisoformat(tf.replace("Z", "+00:00"))
        b = (a + dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"dataset": "BOD", "settlementDate": tf[:10], "settlementPeriod": 1, "timeFrom": tf,
                "timeTo": b, "levelFrom": 0, "levelTo": 0, "pairId": pid, "offer": offer, "bid": bid,
                "nationalGridBmUnit": unit[2:], "bmUnit": unit}
    recs = [
        rec("2020-01-01T00:30:00Z", 1, 45.67, 12.34),
        rec("2020-01-01T00:00:00Z", 2, 9999.0, -9999.0),
        rec("2020-01-01T00:00:00Z", -1, 0.1, -0.29),
        rec("2020-01-01T00:00:00Z", 1, 99.99, 1.01),
        rec("2020-01-01T00:00:00Z", 1, 99.99, 1.01),           # exact duplicate
        rec("2019-12-31T23:30:00Z", 1, 1.0, 1.0),              # previous year
        rec("2021-01-01T00:00:00Z", 1, 2.0, 2.0),              # inclusive upper bound -> next year
    ]
    info, streams, layout = derive(recs, "T_X-1", 2020)
    assert info["duplicate_records"] == 1 and info["records"] == 4, info
    assert streams["offer"] == [10, 9999, 999900, 4567], streams
    assert streams["bid"] == [-29, 101, -999900, 1234], streams
    assert layout["pairs_per_period_rle"] == [[3, 1], [1, 1]], layout
    assert info["gap_count"] == 1 and info["conflicting_pair_keys"] == 0
    ref, inp = reference(recs, 2020)
    assert ref == streams and inp["records"] == 4 and inp["lattice"], (ref, inp)
    raw = array("i", streams["offer"])
    if sys.byteorder != "little":
        raw.byteswap()
    assert raw.tobytes() == struct.pack("<4i", 10, 9999, 999900, 4567)
    # off-lattice and conflicting key detection
    bad = recs + [rec("2020-01-01T00:00:00Z", 1, 99.98, 1.01), rec("2020-01-01T01:00:00Z", 1, 1.005, 1.0)]
    info2, _s, _l = derive(bad, "T_X-1", 2020)
    assert info2["conflicting_pair_keys"] == 1 and info2["off_lattice_prices"] == 1, info2
    assert "conflicting_pair_keys" in info2["exclusion_reasons"] and "off_lattice_prices" in info2["exclusion_reasons"]
    _r2, inp2 = reference(bad, 2020)
    assert inp2["conflicts"] == 1 and not inp2["lattice"], inp2
    # pence rounding agreement on a dense 2-decimal grid
    for c in range(-1000000, 1000001, 7):
        v = c / 100
        assert to_pence(v) == c == dec_pence(v), (v, to_pence(v), dec_pence(v))
    log("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    j = sub.add_parser("jobs")
    j.add_argument("--recipe-dir", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--unit", required=True)
    v.add_argument("--year", required=True)
    sub.add_parser("selftest")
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
    return {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify,
            "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
