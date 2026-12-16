#!/usr/bin/env python3
"""Build DWD CDC hourly total cloud cover (V_N, oktas), human-observer rows, uint8.

Usage: cloud.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip, product member produkt_n_stunde_*.txt (latin-1, ';'-separated,
fields STATIONS_ID;MESS_DATUM;QN_8;V_N_I;V_N;eor, padded with spaces; the
header literally reads ' V_N'):
  * every row must have 6 fields ending in 'eor', the station id of the zip
    and a 10-digit MESS_DATUM (YYYYMMDDHH, UTC); MESS_DATUM must be strictly
    increasing (fatal otherwise).
  * V_N_I (stripped) == 'P' (observed by a human person) AND V_N an integer
    0..8 -> kept, in file order (time order).
  * every other row is dropped and counted:
      V_N_I == 'I' (instrument / ceilometer-algorithm)  -> rows_instrument_I
      V_N_I == '-999' (index missing)                    -> rows_flag_missing
      any other V_N_I                                    -> rows_flag_other
      P with V_N == -1 (sky not discernible, undocumented in the PDF, SYNOP '/')
                                                         -> rows_P_obscured_minus1
      P with V_N == -999                                 -> rows_P_missing_999
      P with any other V_N                               -> rows_P_out_of_range
  * no gap filling: samples are the reported observer hours concatenated in
    time order (older decades often hold 3 or 8 observations per day).
  * station kept when >= 1000 values remain, >= 5 distinct okta values occur
    and no single value reaches 80% of the station's values.
Output: one uint8 sample per station: samples/<id>/total_cloud_cover_okta_u8/station_<id>.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_total_cloud_cover_okta_u8"
SERIES_ID = "total_cloud_cover_okta_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_8", "V_N_I", "V_N", "eor"]
MIN_VALUES = 1000
MIN_DISTINCT = 5
MAX_TOP_SHARE = 0.80


def process_zip(path: Path, sid: int) -> dict:
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith("produkt_n_stunde_") and n.endswith(".txt")]
        if len(names) != 1:
            raise SystemExit(f"{path.name}: product members {names}")
        text = z.read(names[0]).decode("latin-1")
    lines = text.splitlines()
    if [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[0]!r}")
    st = collections.Counter()
    vals = bytearray()
    first_ts = last_ts = None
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
        flag = f[3].strip()
        if flag != "P":
            if flag == "I":
                st["rows_instrument_I"] += 1
            elif flag == "-999":
                st["rows_flag_missing"] += 1
            else:
                st["rows_flag_other"] += 1
            continue
        v = int(f[4])
        if 0 <= v <= 8:
            vals.append(v)
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        elif v == -1:
            st["rows_P_obscured_minus1"] += 1
        elif v == -999:
            st["rows_P_missing_999"] += 1
        else:
            st["rows_P_out_of_range"] += 1
    info = {"stats": dict(st), "values": bytes(vals), "first": first_ts, "last": last_ts}
    n = len(vals)
    if n < MIN_VALUES:
        info["excluded"] = f"only {n} observer values (< {MIN_VALUES})"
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
            "min": min(data),
            "max": max(data),
            "distinct_values": len(c),
            "top_value_share": round(c.most_common(1)[0][1] / n, 6),
            "okta0_fraction": round(c[0] / n, 6),
            "okta8_fraction": round(c[8] / n, 6),
            "rows_total": s.get("rows_total", 0),
            "rows_instrument_I_dropped": s.get("rows_instrument_I", 0),
            "rows_flag_missing_dropped": s.get("rows_flag_missing", 0),
            "rows_P_obscured_minus1_dropped": s.get("rows_P_obscured_minus1", 0),
            "rows_P_missing_999_dropped": s.get("rows_P_missing_999", 0),
            "rows_other_dropped": s.get("rows_flag_other", 0) + s.get("rows_P_out_of_range", 0),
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
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "top_value_share_overall": round(max(hist_all.values()) / n_vals, 6) if n_vals else None,
        "max_station_top_value_share": max((r["top_value_share"] for r in index_rows), default=None),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={dict(totals)}")
    print(f"value_histogram={stats['value_histogram']} max_station_top_share={stats['max_station_top_value_share']}")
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
