#!/usr/bin/env python3
"""Build DWD CDC hourly lowest-layer cloud genus codes (V_S1_CS), uint8.

Usage: cs.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip, product member produkt_cs_stunde_*.txt (latin-1,
';'-separated, space padded, 22 fields:
STATIONS_ID;MESS_DATUM;QN_8;V_N;V_N_I;V_S1_CS;V_S1_CSA;V_S1_HHS;V_S1_NS;
V_S2_*..V_S4_* (4 fields each);eor). Only MESS_DATUM, V_N, V_N_I, V_S1_CS and
V_S1_CSA (consistency check only) are read. Layers 2-4, heights (HHS) and
layer amounts (NS) are never used.

Row checks (fatal otherwise): exactly 22 fields ending in 'eor', the station
id of the zip, a 10-digit MESS_DATUM (YYYYMMDDHH, UTC) that is strictly
increasing (a duplicate timestamp stops the build), an integer V_N, and
V_S1_CS in {-999, -1, 0..9}.

Codes: V_S1_CS is the WMO cloud genus of the first (lowest) reported layer
(DWD metadata: 'Wolkengattung in der ersten Schicht'): 0 Ci, 1 Cc, 2 Cs,
3 Ac, 4 As, 5 Ns, 6 Sc, 7 St, 8 Cu, 9 Cb. -1 = genus not determinable
(SYNOP '/', almost always with V_N = -1, sky obscured by fog etc.).
-999 = no layer genus reported (mostly clear sky V_N = 0, plus cloudy hours
without a reported genus and obscured hours).

Selection, one rule for every station (homogeneity):
  * Code era: calendar years >= 1991 only. The station parameter metadata
    date V_S1_CS from SYNOP FM 12 reports starting mid-1990 (former West;
    1990 has ~40-45% coverage, a partial year) and late 1991 (former East);
    1981-1989/90 the column is entirely -999. A few stations also carry an
    older FM 11 era (e.g. 00433, hourly 1955-1970), a different code form and
    observing period, which this cut excludes.
  * A station-year qualifies when it has >= 8000 product rows (hourly
    cadence), >= 75% of its rows have V_S1_CS != -999 (genus actually
    reported; transition and post-automation years fall to 0-62%) and
    >= 98% of its rows have V_N_I = 'P' (total cover by a human observer;
    years with instrument cover are partially automated).
  * Per station, the longest run of consecutive qualifying years is kept
    (earliest run on ties) and must span >= 2 years, so each sample is one
    contiguous hourly-era timeline.
  * Missing-value policy inside the run: rows with V_N = -999 (total cloud
    cover itself missing: the observation is incomplete) are dropped and
    counted. All other rows are kept in file (time) order: 0..9 stored as is,
    -1 -> 254, -999 -> 255. Missing hours are not inserted.
  * A station is kept when its run has >= 6 distinct genus codes (0..9) and
    no single stored value reaches 80% of the sample.
Output: samples/<id>/cloud_layer1_genus_code_u8/station_<id>.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_cloud_layer1_genus_code_u8"
SERIES_ID = "cloud_layer1_genus_code_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_8", "V_N", "V_N_I",
          "V_S1_CS", "V_S1_CSA", "V_S1_HHS", "V_S1_NS",
          "V_S2_CS", "V_S2_CSA", "V_S2_HHS", "V_S2_NS",
          "V_S3_CS", "V_S3_CSA", "V_S3_HHS", "V_S3_NS",
          "V_S4_CS", "V_S4_CSA", "V_S4_HHS", "V_S4_NS", "eor"]
CSA = {0: "CI", 1: "CC", 2: "CS", 3: "AC", 4: "AS", 5: "NS", 6: "SC", 7: "ST", 8: "CU", 9: "CB",
       -1: "-1", -999: "-999"}
FIRST_YEAR = 1991
MIN_ROWS_PER_YEAR = 8000
MIN_REPORTED_SHARE = 0.75
MIN_OBSERVER_SHARE = 0.98
MIN_RUN_YEARS = 2
MIN_DISTINCT_GENUS = 6
MAX_TOP_SHARE = 0.80


def code_byte(cs: int) -> int:
    if 0 <= cs <= 9:
        return cs
    if cs == -1:
        return 254
    if cs == -999:
        return 255
    raise ValueError(cs)


def parse_rows(path: Path, sid: int) -> tuple[list[tuple[str, int, str, int]], int]:
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith("produkt_cs_stunde_") and n.endswith(".txt")]
        if len(names) != 1:
            raise SystemExit(f"{path.name}: product members {names}")
        text = z.read(names[0]).decode("latin-1")
    lines = text.splitlines()
    if not lines or [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[:1]!r}")
    rows = []
    prev = ""
    csa_mismatch = 0
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split(";")
        if len(f) != 22 or f[21].strip() != "eor":
            raise SystemExit(f"{path.name}: product row {line!r}")
        if int(f[0]) != sid:
            raise SystemExit(f"{path.name}: station id {f[0]!r} != {sid}")
        ts = f[1].strip()
        if len(ts) != 10 or not ts.isdigit():
            raise SystemExit(f"{path.name}: MESS_DATUM {ts!r}")
        if ts <= prev:
            raise SystemExit(f"{path.name}: MESS_DATUM not strictly increasing (duplicate?) at {ts} after {prev}")
        prev = ts
        vn = int(f[3])
        cs = int(f[5])
        if cs not in CSA:
            raise SystemExit(f"{path.name}: unexpected V_S1_CS {cs} at {ts}")
        if f[6].strip() != CSA[cs]:
            csa_mismatch += 1
        rows.append((ts, vn, f[4].strip(), cs))
    return rows, csa_mismatch


def longest_run(years: list[int]) -> list[int]:
    best: list[int] = []
    cur: list[int] = []
    for y in sorted(years):
        if cur and y == cur[-1] + 1:
            cur.append(y)
        else:
            cur = [y]
        if len(cur) > len(best):
            best = list(cur)
    return best


def process_zip(path: Path, sid: int) -> dict:
    rows, csa_mismatch = parse_rows(path, sid)
    years: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    for ts, vn, vni, cs in rows:
        c = years[int(ts[:4])]
        c["rows"] += 1
        if cs != -999:
            c["reported"] += 1
        if vni == "P":
            c["observer"] += 1
    qual = [y for y, c in years.items()
            if y >= FIRST_YEAR and c["rows"] >= MIN_ROWS_PER_YEAR
            and c["reported"] >= MIN_REPORTED_SHARE * c["rows"]
            and c["observer"] >= MIN_OBSERVER_SHARE * c["rows"]]
    run = longest_run(qual)
    run_set = set(run)
    st = collections.Counter()
    st["rows_total"] = len(rows)
    vals = bytearray()
    first_ts = last_ts = None
    for ts, vn, vni, cs in rows:
        y = int(ts[:4])
        if y not in run_set:
            if y < FIRST_YEAR:
                st["rows_before_1991"] += 1
            elif y in qual:
                st["rows_in_qualifying_years_outside_run"] += 1
            else:
                st["rows_in_nonqualifying_years"] += 1
            continue
        if vn == -999:
            st["rows_vn_missing_dropped"] += 1
            continue
        vals.append(code_byte(cs))
        if first_ts is None:
            first_ts = ts
        last_ts = ts
    info = {
        "stats": dict(st),
        "values": bytes(vals),
        "first": first_ts,
        "last": last_ts,
        "qualifying_years": sorted(qual),
        "run": run,
        "csa_mismatch": csa_mismatch,
    }
    if len(run) < MIN_RUN_YEARS:
        info["excluded"] = f"run of {len(run)} qualifying years (< {MIN_RUN_YEARS}); {len(qual)} qualifying years"
        return info
    c = collections.Counter(vals)
    n = len(vals)
    genus = sum(1 for k in c if k <= 9)
    top = c.most_common(1)[0][1]
    if genus < MIN_DISTINCT_GENUS or top >= MAX_TOP_SHARE * n:
        info["excluded"] = f"degenerate: {genus} distinct genus codes, top share {top / n:.3f}"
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
    run_years_hist = collections.Counter()
    csa_mismatch_total = 0
    for row in plan:
        name, sid_s, st_name, land = row[0], row[3], row[4], row[5]
        info = process_zip(dl / "historical" / name, int(sid_s))
        csa_mismatch_total += info["csa_mismatch"]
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
        run_years_hist.update(info["run"])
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
            "run_first_year": info["run"][0],
            "run_last_year": info["run"][-1],
            "run_years": len(info["run"]),
            "qualifying_years_total": len(info["qualifying_years"]),
            "min": min(data),
            "max": max(data),
            "distinct_values": len(c),
            "distinct_genus_codes": sum(1 for k in c if k <= 9),
            "top_value_share": round(c.most_common(1)[0][1] / n, 6),
            "share_255_no_genus_reported": round(c[255] / n, 6),
            "share_254_not_determinable": round(c[254] / n, 6),
            "rows_total": s.get("rows_total", 0),
            "rows_vn_missing_dropped": s.get("rows_vn_missing_dropped", 0),
            "rows_before_1991_dropped": s.get("rows_before_1991", 0),
            "rows_in_nonqualifying_years_dropped": s.get("rows_in_nonqualifying_years", 0),
            "rows_in_qualifying_years_outside_run_dropped": s.get("rows_in_qualifying_years_outside_run", 0),
            "csa_mismatch_rows": info["csa_mismatch"],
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
        "csa_mismatch_rows_all_zips": csa_mismatch_total,
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "station_years_kept": sum(r["run_years"] for r in index_rows),
        "stations_per_year": {str(k): run_years_hist[k] for k in sorted(run_years_hist)},
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "top_value_share_overall": round(max(hist_all.values()) / n_vals, 6) if n_vals else None,
        "max_station_top_value_share": max((r["top_value_share"] for r in index_rows), default=None),
        "max_station_share_255": max((r["share_255_no_genus_reported"] for r in index_rows), default=None),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"station_years={stats['station_years_kept']} sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={dict(totals)} csa_mismatch_rows={csa_mismatch_total}")
    print(f"value_histogram={stats['value_histogram']}")
    print(f"stations_per_year={stats['stations_per_year']}")
    print(f"max_station_top_share={stats['max_station_top_value_share']} max_station_share_255={stats['max_station_share_255']}")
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
