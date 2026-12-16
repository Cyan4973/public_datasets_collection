#!/usr/bin/env python3
"""Build DWD CDC hourly present-weather codes (WW, WMO 4677 ww 0..99), uint8.

Usage: ww.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip, product member produkt_ww_stunde_*.txt (latin-1, ';'-separated,
fields STATIONS_ID;MESS_DATUM;QN_8;WW;WW_Text;eor, padded with spaces; the
header reads '  WW'). WW_Text is never used.

Row checks (fatal otherwise): exactly 6 fields ending in 'eor', the station id
of the zip, a 10-digit MESS_DATUM (YYYYMMDDHH, UTC) that is strictly
increasing (a duplicate timestamp stops the build), and an integer WW in
{-999, -1} U 0..199.

Selection, one rule for every station (homogeneity):
  * Practice era: calendar years >= 1992 only. From 1990 (former West) and
    1991 (former East) DWD observers omit ww when there is no significant
    weather; the product then holds WW = -1 ("Wetter wurde nicht gemeldet").
    Before that, every observation carried a code and the "no weather" state
    was coded 0..3 (with a different preferred code before and after 1981),
    so earlier years are a different code-usage regime and are excluded.
    1991 is excluded too: in 23 of 65 otherwise qualifying station-years of
    1991 (a transition year) codes 0..3 still make up
    43-48% of reported hours, against a median of ~0.09 and never > 0.25 in
    every year from 1992 on.
  * Cadence: a station-year qualifies only if it has >= 8000 product rows
    (every hour reported; -1 rows count, they are reported hours). This drops
    3-hourly / 8-per-day / daytime-only years and partial first/last years.
  * Manual code table only: a station-year qualifies only if it has no WW in
    100..199 (automatic-station wawa, WMO 4680 shifted by 100). Switch years
    and automatic years are dropped whole; wawa is never remapped to ww.
  * In qualifying station-years, rows with WW in 0..99 are kept in file
    (time) order and written unchanged as uint8. WW = -1 and WW = -999 rows
    are dropped and counted. No gap filling.
  * A station is kept when it has >= 10000 kept values, >= 10 distinct codes
    and no single code reaches 80% of its values.
Output: samples/<id>/present_weather_ww_code_u8/station_<id>.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_present_weather_ww_code_u8"
SERIES_ID = "present_weather_ww_code_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_8", "WW", "WW_Text", "eor"]
FIRST_YEAR = 1992
MIN_ROWS_PER_YEAR = 8000
MIN_VALUES = 10000
MIN_DISTINCT = 10
MAX_TOP_SHARE = 0.80


def parse_rows(path: Path, sid: int) -> list[tuple[str, int]]:
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith("produkt_ww_stunde_") and n.endswith(".txt")]
        if len(names) != 1:
            raise SystemExit(f"{path.name}: product members {names}")
        text = z.read(names[0]).decode("latin-1")
    lines = text.splitlines()
    if not lines or [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[:1]!r}")
    rows = []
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
            raise SystemExit(f"{path.name}: MESS_DATUM not strictly increasing (duplicate?) at {ts} after {prev}")
        prev = ts
        v = int(f[3])
        if not (v in (-999, -1) or 0 <= v <= 199):
            raise SystemExit(f"{path.name}: unexpected WW {v} at {ts}")
        rows.append((ts, v))
    return rows


def process_zip(path: Path, sid: int) -> dict:
    rows = parse_rows(path, sid)
    years: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for ts, v in rows:
        c = years[ts[:4]]
        c["rows"] += 1
        if v >= 100:
            c["wawa"] += 1
    qual = {y for y, c in years.items()
            if int(y) >= FIRST_YEAR and c["rows"] >= MIN_ROWS_PER_YEAR and c["wawa"] == 0}
    st = collections.Counter()
    st["rows_total"] = len(rows)
    vals = bytearray()
    first_ts = last_ts = None
    for ts, v in rows:
        y = ts[:4]
        if y not in qual:
            if int(y) < FIRST_YEAR:
                st["rows_before_1992"] += 1
            elif years[y]["wawa"]:
                st["rows_in_wawa_years"] += 1
            else:
                st["rows_in_sparse_years"] += 1
            continue
        if 0 <= v <= 99:
            vals.append(v)
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        elif v == -1:
            st["rows_minus1_not_reported"] += 1
        else:
            st["rows_missing_999"] += 1
    info = {
        "stats": dict(st),
        "values": bytes(vals),
        "first": first_ts,
        "last": last_ts,
        "years": sorted(qual),
        "wawa_rows": sum(c["wawa"] for c in years.values()),
    }
    n = len(vals)
    if n < MIN_VALUES:
        info["excluded"] = f"only {n} values in {len(qual)} qualifying years (< {MIN_VALUES})"
        return info
    c = collections.Counter(vals)
    top = c.most_common(1)[0][1]
    if len(c) < MIN_DISTINCT or top >= MAX_TOP_SHARE * n:
        info["excluded"] = f"degenerate: {len(c)} distinct, top share {top / n:.3f}"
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
    totals = collections.Counter()
    for row in plan:
        name, sid_s, st_name, land = row[0], row[3], row[4], row[5]
        info = process_zip(dl / "historical" / name, int(sid_s))
        for k, v in info["stats"].items():
            totals[k] += v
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
            "qualifying_years": len(info["years"]),
            "first_year": info["years"][0],
            "last_year": info["years"][-1],
            "min": min(data),
            "max": max(data),
            "distinct_values": len(c),
            "top_value_share": round(c.most_common(1)[0][1] / n, 6),
            "share_codes_0_3": round(sum(c[i] for i in range(4)) / n, 6),
            "share_code_10": round(c[10] / n, 6),
            "rows_total": s.get("rows_total", 0),
            "rows_minus1_not_reported_dropped": s.get("rows_minus1_not_reported", 0),
            "rows_missing_999_dropped": s.get("rows_missing_999", 0),
            "rows_before_1992_dropped": s.get("rows_before_1992", 0),
            "rows_in_sparse_years_dropped": s.get("rows_in_sparse_years", 0),
            "rows_in_wawa_years_dropped": s.get("rows_in_wawa_years", 0),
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
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "station_years_kept": sum(r["qualifying_years"] for r in index_rows),
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "top_value_share_overall": round(max(hist_all.values()) / n_vals, 6) if n_vals else None,
        "max_station_top_value_share": max((r["top_value_share"] for r in index_rows), default=None),
        "max_station_share_codes_0_3": max((r["share_codes_0_3"] for r in index_rows), default=None),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"station_years={stats['station_years_kept']} sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={dict(totals)}")
    print(f"value_histogram={stats['value_histogram']}")
    print(f"max_station_top_share={stats['max_station_top_value_share']} "
          f"max_station_share_0_3={stats['max_station_share_codes_0_3']}")
    if len(index_rows) < 20:
        raise SystemExit(f"only {len(index_rows)} stations kept; expected far more")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
