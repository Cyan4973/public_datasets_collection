#!/usr/bin/env python3
"""Build DWD CDC hourly mean wind direction (D) in tens of degrees, uint8.

Usage: wind.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip, product member produkt_ff_stunde_*.txt (latin-1, ';'-separated,
fields STATIONS_ID;MESS_DATUM;QN_3;F;D;eor, padded with spaces; the header
literally reads '   F;   D'). The Metadaten_* members are not read here.

Row rules:
  * every row must have 6 fields ending in 'eor', the station id of the zip
    and a 10-digit MESS_DATUM (YYYYMMDDHH); MESS_DATUM must be strictly
    increasing (fatal otherwise).
  * D (stripped) must parse as an integer. D == -999 (missing) and D == 990
    (variable / undefined direction) are dropped and counted. Any other
    integer that is not a multiple of 10 in 0..360 is an isolated keying error
    (the 2026-06-10 version has exactly 4 in 113M valid rows: 13, 28, 3, 223
    at stations 01078, 01303, 02483, 05371 in 1996-1997); such rows are
    dropped and counted (rows_off_lattice), but more than MAX_OFF_PER_STATION
    in one station or MAX_OFF_TOTAL overall is fatal. 0 = calm
    (reported with F = 0), 10..360 = direction the wind blows from, 360 =
    north. No remapping: the stored value is D // 10 (0..36).
  * F (speed) and QN_3 are not used.

Lattice (era homogeneity) rule, per station and calendar year (MESS_DATUM[:4])
of the valid values: the 36-point (10-degree) wind rose gives about 50% odd
codes among the non-calm codes 1..36. Some early records (e.g. Potsdam
1967-1970) only use even codes (a 16-direction rose rounded to 20 degrees),
and a 32-point rose rounded to 10 degrees would leave codes unused. A station
year is kept only if
  - it has >= 100 non-calm values (otherwise the lattice cannot be checked),
  - the odd-code share of its non-calm values is within 0.25..0.75,
  - when it has >= 4000 non-calm values, all 36 codes 1..36 occur, and
  - when it has 1000..3999 non-calm values, >= 30 distinct codes 1..36 occur
    (reason missing_codes_small).
Other station years are dropped whole and counted (lattice_years_dropped,
with the reason).

Month rule (applied inside kept years): a station month (MESS_DATUM[:6]) with
>= 300 non-calm values whose odd-code share among codes 1..36 is outside
0.15..0.85 (even-only 20-degree-rose months) is dropped and counted
(months_odd_share_dropped).

Cross-station duplicate months: stations are processed in plan order
(ascending station id). Every kept station month with >= 100 kept values is
keyed on the exact ordered sequence of its (MESS_DATUM, code) pairs. If an
earlier, emitted station already emitted the same key, the month is dropped
from the later station and counted (months_duplicate_dropped,
values_duplicate_dropped; triples in ingest_stats.json). This removes e.g. the
Potsdam Saekularstation 03988 months that are exact copies of 03987.

Kept months stay in stored time order; no gap filling, so a sample is the
concatenation of the station's valid hours.

Station rule (evaluated on what remains after the year, month and duplicate
tests): kept when >= 1000 values remain, >= 10 distinct codes occur and no
single code reaches 80% of the station's values.

Output: one uint8 sample per station:
  samples/<id>/wind_direction_decadeg_u8/station_<5-digit id>.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_wind_direction_decadeg_u8"
SERIES_ID = "wind_direction_decadeg_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_3", "F", "D", "eor"]
MIN_VALUES = 1000
MIN_DISTINCT = 10
MAX_TOP_SHARE = 0.80
YEAR_MIN_NONCALM = 100
ODD_SHARE_LO, ODD_SHARE_HI = 0.25, 0.75
FULL_ROSE_MIN_NONCALM = 4000
SMALL_ROSE_MIN_NONCALM = 1000
SMALL_ROSE_MIN_CODES = 30
MONTH_MIN_NONCALM = 300
MONTH_ODD_LO, MONTH_ODD_HI = 0.15, 0.85
DUP_MIN_VALUES = 100
MAX_OFF_PER_STATION = 3
MAX_OFF_TOTAL = 20


def year_verdict(codes: bytearray) -> str:
    """Return 'ok' or a drop reason for one station year of codes 0..36."""
    c = collections.Counter(codes)
    noncalm = len(codes) - c[0]
    if noncalm < YEAR_MIN_NONCALM:
        return "too_few_noncalm"
    odd = sum(v for k, v in c.items() if k % 2 == 1)
    share = odd / noncalm
    if not ODD_SHARE_LO <= share <= ODD_SHARE_HI:
        return "odd_share"
    if noncalm >= FULL_ROSE_MIN_NONCALM and any(c[k] == 0 for k in range(1, 37)):
        return "missing_codes"
    if SMALL_ROSE_MIN_NONCALM <= noncalm < FULL_ROSE_MIN_NONCALM and \
            sum(1 for k in range(1, 37) if c[k]) < SMALL_ROSE_MIN_CODES:
        return "missing_codes_small"
    return "ok"


def month_odd_share_bad(codes: bytearray) -> bool:
    noncalm = sum(1 for v in codes if v)
    if noncalm < MONTH_MIN_NONCALM:
        return False
    share = sum(1 for v in codes if v % 2 == 1) / noncalm
    return not MONTH_ODD_LO <= share <= MONTH_ODD_HI


def process_zip(path: Path, sid: int) -> dict:
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith("produkt_ff_stunde_") and n.endswith(".txt")]
        if len(names) != 1:
            raise SystemExit(f"{path.name}: product members {names}")
        text = z.read(names[0]).decode("latin-1")
    lines = text.splitlines()
    if [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[0]!r}")
    st = collections.Counter()
    years: dict[str, bytearray] = {}
    year_ts: dict[str, list] = {}
    prev = ""
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split(";")
        if len(f) != 6 or f[5].strip() != "eor":
            raise SystemExit(f"{path.name}: product row {line!r}")
        if int(f[0]) != sid:
            raise SystemExit(f"{path.name}: station id {f[0]!r} != {sid}")
        ts = f[1].strip()
        if len(ts) != 10 or not ts.isdigit():
            raise SystemExit(f"{path.name}: MESS_DATUM {ts!r}")
        if ts <= prev:
            raise SystemExit(f"{path.name}: MESS_DATUM not strictly increasing at {ts} after {prev}")
        prev = ts
        st["rows_total"] += 1
        d = int(f[4])
        if d == -999:
            st["rows_missing_999"] += 1
            continue
        if d == 990:
            st["rows_variable_990"] += 1
            continue
        if d < 0 or d > 360 or d % 10:
            st["rows_off_lattice"] += 1
            print(f"{path.name}: dropped off-lattice D value {d}: {line.strip()!r}")
            if st["rows_off_lattice"] > MAX_OFF_PER_STATION:
                raise SystemExit(f"{path.name}: more than {MAX_OFF_PER_STATION} off-lattice D values")
            continue
        y = ts[:4]
        if y not in years:
            years[y] = bytearray()
            year_ts[y] = []
        years[y].append(d // 10)
        year_ts[y].append(ts)
    months = []  # (month, [ts...], bytearray codes) of kept years, time order
    dropped_years = {}
    odd_months = []
    for y in sorted(years):
        verdict = year_verdict(years[y])
        if verdict != "ok":
            dropped_years[y] = verdict
            st["values_lattice_dropped"] += len(years[y])
            st[f"years_dropped_{verdict}"] += 1
            continue
        st["years_kept"] += 1
        cur = None
        for ts, v in zip(year_ts[y], years[y]):
            m = ts[:6]
            if cur is None or cur[0] != m:
                cur = (m, [], bytearray())
                months.append(cur)
            cur[1].append(ts)
            cur[2].append(v)
    kept = []
    for m in months:
        if month_odd_share_bad(m[2]):
            odd_months.append(m[0])
            st["months_odd_share_dropped"] += 1
            st["values_odd_share_dropped"] += len(m[2])
            continue
        kept.append(m)
    return {"stats": st, "months": kept, "dropped_years": dropped_years, "odd_months": odd_months}


def month_key(m) -> bytes:
    h = hashlib.sha256()
    for ts, v in zip(m[1], m[2]):
        h.update(ts.encode("ascii"))
        h.update(bytes((v,)))
    return h.digest()


def finish_station(info: dict, sid_s: str, emitted: dict, dup_triples: list) -> dict:
    """Drop months already emitted by an earlier station, then apply the station rule."""
    st = info["stats"]
    keep = []
    keys = []
    for m in info["months"]:
        k = month_key(m) if len(m[2]) >= DUP_MIN_VALUES else None
        if k is not None and k in emitted:
            dup_triples.append([sid_s, emitted[k], m[0]])
            st["months_duplicate_dropped"] += 1
            st["values_duplicate_dropped"] += len(m[2])
            continue
        keep.append(m)
        keys.append(k)
    vals = bytearray()
    for m in keep:
        vals += m[2]
    info["values"] = bytes(vals)
    info["first"] = keep[0][1][0] if keep else None
    info["last"] = keep[-1][1][-1] if keep else None
    n = len(vals)
    if n < MIN_VALUES:
        info["excluded"] = f"only {n} lattice-checked values (< {MIN_VALUES})"
        return info
    c = collections.Counter(vals)
    top = c.most_common(1)[0][1]
    if len(c) < MIN_DISTINCT or top >= MAX_TOP_SHARE * n:
        info["excluded"] = f"degenerate: {len(c)} distinct, top share {top / n:.3f}"
        return info
    for k in keys:
        if k is not None:
            emitted.setdefault(k, sid_s)
    return info


def build(root: Path) -> int:
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    hist_all = collections.Counter()
    index_rows = []
    excluded = {}
    dropped_years_all = {}
    totals = collections.Counter()
    emitted: dict[bytes, str] = {}
    dup_triples: list = []
    odd_months_all = {}
    sids = [row[3] for row in plan]
    if sids != sorted(sids) or len(set(sids)) != len(sids):
        raise SystemExit("plan.tsv is not in strictly ascending station id order")
    for row in plan:
        name, sid_s, st_name, land = row[0], row[3], row[4], row[5]
        info = process_zip(dl / "historical" / name, int(sid_s))
        info = finish_station(info, sid_s, emitted, dup_triples)
        if info["odd_months"]:
            odd_months_all[sid_s] = info["odd_months"]
        for k, v in info["stats"].items():
            totals[k] += v
        if info["dropped_years"]:
            dropped_years_all[sid_s] = info["dropped_years"]
        if "excluded" in info:
            excluded[sid_s] = info["excluded"]
            totals["values_in_excluded_stations"] += len(info["values"])
            continue
        data = info["values"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        (root / rel).write_bytes(data)
        c = collections.Counter(data)
        hist_all.update(c)
        n = len(data)
        s = info["stats"]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "sha256": hashlib.sha256(data).hexdigest(),
            "station_id": sid_s,
            "station_name": st_name,
            "bundesland": land,
            "source_zip": name,
            "first_mess_datum": info["first"],
            "last_mess_datum": info["last"],
            "min": min(data),
            "max": max(data),
            "distinct_values": len(c),
            "top_value": c.most_common(1)[0][0],
            "top_value_share": round(c.most_common(1)[0][1] / n, 6),
            "calm0_fraction": round(c[0] / n, 6),
            "rows_total": s.get("rows_total", 0),
            "rows_missing_999_dropped": s.get("rows_missing_999", 0),
            "rows_variable_990_dropped": s.get("rows_variable_990", 0),
            "rows_off_lattice_dropped": s.get("rows_off_lattice", 0),
            "values_lattice_dropped": s.get("values_lattice_dropped", 0),
            "months_odd_share_dropped": s.get("months_odd_share_dropped", 0),
            "values_odd_share_dropped": s.get("values_odd_share_dropped", 0),
            "months_duplicate_dropped": s.get("months_duplicate_dropped", 0),
            "values_duplicate_dropped": s.get("values_duplicate_dropped", 0),
            "years_kept": s.get("years_kept", 0),
            "years_dropped": info["dropped_years"],
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    n_vals = sum(r["value_count"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {
        "stations_planned": len(plan),
        "stations_kept": len(index_rows),
        "stations_excluded": excluded,
        "row_totals": dict(totals),
        "lattice_years_dropped": dropped_years_all,
        "odd_share_months_dropped": odd_months_all,
        "duplicate_months_dropped_station_earlier_month": dup_triples,
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "top_value_share_overall": round(max(hist_all.values()) / n_vals, 6) if n_vals else None,
        "max_station_top_value_share": max((r["top_value_share"] for r in index_rows), default=None),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={dict(totals)}")
    print(f"stations_with_lattice_drops={len(dropped_years_all)} "
          f"odd_share_months={sum(len(v) for v in odd_months_all.values())} duplicate_months={len(dup_triples)}")
    pairs = collections.Counter((a, b) for a, b, _ in dup_triples)
    print(f"duplicate (station, earlier_station) month counts: {dict(pairs)}")
    print(f"value_histogram={stats['value_histogram']} max_station_top_share={stats['max_station_top_value_share']}")
    if totals["rows_off_lattice"] > MAX_OFF_TOTAL:
        raise SystemExit(f"{totals['rows_off_lattice']} off-lattice D values overall (> {MAX_OFF_TOTAL})")
    if len(index_rows) < 50:
        raise SystemExit(f"only {len(index_rows)} stations kept; expected well over 50")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
