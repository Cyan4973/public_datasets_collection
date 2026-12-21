#!/usr/bin/env python3
"""Build DWD CDC daily total snow depth (SH_TAG, integer cm) per station, uint8.

Usage: sh.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip (tageswerte_RR_<id>_<begin>_<end>_hist.zip):
  * product member produkt_nieder_tag_*.txt (latin-1, ';'-separated, header
    STATIONS_ID;MESS_DATUM;QN_6;  RS; RSF;SH_TAG;NSH_TAG;eor, fields padded
    with spaces). Only SH_TAG (Schneehoehe Tageswert, cm) is used; RS, RSF,
    NSH_TAG and QN_6 are ignored.
  * Metadaten_Geographie_<id>.txt (elevation history) for the elevation rule.
  * Metadaten_Parameter_nieder_tag_<id>.txt (SH_TAG Datenquelle periods) is
    read for bookkeeping only (which processes overlap the kept window).

Every product row must have 8 fields ending in 'eor', the zip's station id,
an 8-digit valid calendar date, and an integer SH_TAG (whitespace stripped).
Violations stop the build (download.sh already checked them).

Reporting regimes. SH_TAG in one station file mixes three regimes (author
probes, 24 random stations):
  (a) early periods (before 1958/1979 at most stations): only snow days carry
      a value; snow-free days are -999, so 0 is never reported;
  (b) full daily reporting: 0 on snow-free days all year round;
  (c) from 2012 at some stations: May-September is -999 (not observed).
Only regime (b) is one coherent quantity with the missing sentinel meaning
"missing". One rule per station selects it:
  * a calendar year Y "fully reports" when the number of valid (non -999)
    SH_TAG days in Y is >= 90% of the days of Y (10*valid >= 9*days) AND the
    number of valid days in June-August of Y is >= 83 (90% of 92);
  * the kept window is the LONGEST run of consecutive fully reporting years
    (ties: the earliest run). Rows outside it are dropped.
  * kept rows stay in file (date) order; absent dates are not inserted.
    SH_TAG >= 0 is written unchanged as one uint8; -999 inside the window is
    written in place as 255 (index field missing_255_count).
Station exclusions (never clamped; counted in filtered/<id>/ingest_stats.json):
  * no fully reporting year;
  * MESS_DATUM not strictly increasing (duplicate/out-of-order dates);
  * an SH_TAG value < 0 other than -999 anywhere in the file;
  * any elevation in Metadaten_Geographie_<id>.txt > 600 m;
  * fewer than 3650 valid values in the window;
  * valid maximum in the window > 254 (does not fit uint8 next to 255);
  * fewer than 2 distinct valid values in the window (constant).
Output: samples/<id>/snow_depth_sh_tag_cm_u8/station_<id>.bin
"""
from __future__ import annotations

import calendar
import collections
import hashlib
import json
import sys
import zipfile
from datetime import date
from pathlib import Path

DATASET_ID = "dwd_cdc_daily_snow_depth_sh_tag_cm_u8"
SERIES_ID = "snow_depth_sh_tag_cm_u8"
HEADER = ["STATIONS_ID", "MESS_DATUM", "QN_6", "RS", "RSF", "SH_TAG", "NSH_TAG", "eor"]
SH_COL = 5
MISSING_IN = -999
MISSING_OUT = 255
SUMMER = ("06", "07", "08")
SUMMER_MIN_VALID = 83
MIN_VALID = 3650
MAX_VALID = 254
MAX_ELEVATION_M = 600.0


def classify_source(text: str) -> str:
    if text.startswith("KLIDADIGI"):
        return "klidadigi_rekeyed"
    if "generiert aus SYNOP" in text:
        return "synop_06utc"
    if "ANKONDA" in text or ("Nst(k)" in text and "06 UTC" in text):
        return "nstk_ankonda_06utc"
    if "Niederschlagsroutine des eMD" in text:
        return "emd_precip_routine_7moz"
    if "Niederschlagsroutine des DWD oder Vorg" in text:
        return "precip_routine_7moz"
    return "other"


def read_zip(path: Path, sid: int):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        prod = [n for n in names if n.startswith("produkt_nieder_tag_") and n.endswith(".txt")]
        if len(prod) != 1:
            raise SystemExit(f"{path.name}: product members {prod}")
        lines = z.read(prod[0]).decode("latin-1").splitlines()
        geo_name = f"Metadaten_Geographie_{sid:05d}.txt"
        geo = z.read(geo_name).decode("latin-1").splitlines() if geo_name in names else []
        par_name = f"Metadaten_Parameter_nieder_tag_{sid:05d}.txt"
        par = z.read(par_name).decode("latin-1").splitlines() if par_name in names else []
    elevations = []
    for gl in geo[1:]:
        f = [x.strip() for x in gl.split(";")]
        if len(f) >= 2 and f[0].isdigit():
            elevations.append(float(f[1]))
    sources = []
    for pl in par[1:]:
        f = [x.strip() for x in pl.split(";")]
        if len(f) >= 8 and f[0].isdigit() and f[4] == "SH_TAG" and (f[1] + f[2]).isdigit():
            sources.append((f[1], f[2], classify_source(f[7])))
    return lines, elevations, sources


def parse_rows(path: Path, sid: int, lines: list[str]) -> list[tuple[str, int]]:
    if not lines or [c.strip() for c in lines[0].split(";")] != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[:1]!r}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split(";")
        if len(f) != 8 or f[7].strip() != "eor":
            raise SystemExit(f"{path.name}: product row {line!r}")
        if int(f[0]) != sid:
            raise SystemExit(f"{path.name}: station id {f[0]!r} != {sid}")
        d = f[1].strip()
        if len(d) != 8 or not d.isdigit():
            raise SystemExit(f"{path.name}: MESS_DATUM {d!r}")
        date(int(d[:4]), int(d[4:6]), int(d[6:]))  # raises on invalid dates
        rows.append((d, int(f[SH_COL].strip())))
    return rows


def full_years(rows: list[tuple[str, int]]) -> set[int]:
    valid = collections.Counter()
    summer = collections.Counter()
    for d, v in rows:
        if v == MISSING_IN:
            continue
        y = int(d[:4])
        valid[y] += 1
        if d[4:6] in SUMMER:
            summer[y] += 1
    out = set()
    for y, n in valid.items():
        days = 366 if calendar.isleap(y) else 365
        if 10 * n >= 9 * days and summer[y] >= SUMMER_MIN_VALID:
            out.add(y)
    return out


def longest_run(years: set[int]) -> tuple[int, int] | None:
    best = None
    for y in sorted(years):
        if y - 1 in years:
            continue
        e = y
        while e + 1 in years:
            e += 1
        if best is None or e - y > best[1] - best[0]:
            best = (y, e)
    return best


def process_zip(path: Path, sid: int) -> dict:
    lines, elevations, sources = read_zip(path, sid)
    rows = parse_rows(path, sid, lines)
    info: dict = {"rows_total": len(rows), "elev_max": max(elevations) if elevations else None}
    if any(rows[i][0] <= rows[i - 1][0] for i in range(1, len(rows))):
        info["excluded"] = "dates_not_strictly_increasing"
        return info
    bad = sorted({v for _, v in rows if v < 0 and v != MISSING_IN})
    if bad:
        info["excluded"] = f"out_of_domain_values {bad[:5]}"
        return info
    if elevations and max(elevations) > MAX_ELEVATION_M:
        info["excluded"] = f"elevation_history_gt_600 ({max(elevations)})"
        return info
    yrs = full_years(rows)
    run = longest_run(yrs)
    info["full_years"] = len(yrs)
    if run is None:
        info["excluded"] = "no_fully_reporting_year"
        return info
    a, b = run
    kept = [(d, v) for d, v in rows if a <= int(d[:4]) <= b]
    valid_vals = [v for _, v in kept if v != MISSING_IN]
    info.update({
        "run": (a, b),
        "first": kept[0][0],
        "last": kept[-1][0],
        "calendar_days": (date(b, 12, 31) - date(a, 1, 1)).days + 1,
        "rows_outside_window": len(rows) - len(kept),
        "sources_in_window": sorted({c for s, e, c in sources if s <= f"{b}1231" and e >= f"{a}0101"}),
    })
    if len(valid_vals) < MIN_VALID:
        info["excluded"] = f"thin_window ({len(valid_vals)} valid < {MIN_VALID})"
        return info
    if max(valid_vals) > MAX_VALID:
        info["excluded"] = f"valid_max_gt_254 ({max(valid_vals)})"
        return info
    if len(set(valid_vals)) < 2:
        info["excluded"] = "constant"
        return info
    info["values"] = bytes(MISSING_OUT if v == MISSING_IN else v for _, v in kept)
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
    excluded: dict[str, str] = {}
    reasons = collections.Counter()
    sources_kept = collections.Counter()
    rows_total = rows_outside = 0
    for row in plan:
        name, sid_s, st_name, land, elev = row[0], row[3], row[4], row[5], row[6]
        info = process_zip(dl / "historical" / name, int(sid_s))
        rows_total += info["rows_total"]
        if "excluded" in info:
            excluded[sid_s] = info["excluded"]
            reasons[info["excluded"].split(" ")[0]] += 1
            continue
        data = info["values"]
        rows_outside += info["rows_outside_window"]
        for s in info["sources_in_window"]:
            sources_kept[s] += 1
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        (root / rel).write_bytes(data)
        c = collections.Counter(data)
        hist_all.update(c)
        n = len(data)
        valid = [b for b in c if b != MISSING_OUT]
        nvalid = n - c[MISSING_OUT]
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
            "station_list_elevation_m": int(elev),
            "geographie_elevation_max_m": info["elev_max"],
            "source_zip": name,
            "window_first_year": info["run"][0],
            "window_last_year": info["run"][1],
            "first_mess_datum": info["first"],
            "last_mess_datum": info["last"],
            "absent_days_in_window": info["calendar_days"] - n,
            "fully_reporting_years_total": info["full_years"],
            "sh_tag_sources_in_window": info["sources_in_window"],
            "min": min(data),
            "max": max(data),
            "valid_min": min(valid),
            "valid_max": max(valid),
            "missing_255_count": c[MISSING_OUT],
            "zero_share_of_valid": round(c[0] / nvalid, 6),
            "distinct_valid_values": len(valid),
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    n_vals = sum(r["value_count"] for r in index_rows)
    sizes = sorted(r["value_count"] for r in index_rows)
    n_valid = n_vals - hist_all[MISSING_OUT]
    stats = {
        "stations_planned": len(plan),
        "stations_kept": len(index_rows),
        "exclusion_reasons": dict(reasons),
        "stations_excluded": excluded,
        "rows_total_all_planned": rows_total,
        "rows_outside_window_in_kept_stations": rows_outside,
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "missing_255_total": hist_all[MISSING_OUT],
        "absent_days_in_windows_total": sum(r["absent_days_in_window"] for r in index_rows),
        "values_per_sample_min_median_max": [sizes[0], sizes[len(sizes) // 2], sizes[-1]] if sizes else None,
        "window_years_min_median_max": (lambda w: [w[0], w[len(w) // 2], w[-1]])(
            sorted(r["window_last_year"] - r["window_first_year"] + 1 for r in index_rows)) if index_rows else None,
        "window_first_year_histogram_by_decade": dict(sorted(collections.Counter(
            str(r["window_first_year"] // 10 * 10) for r in index_rows).items())),
        "sh_tag_sources_in_kept_windows": dict(sources_kept),
        "zero_share_of_valid_overall": round(hist_all[0] / n_valid, 6) if n_valid else None,
        "distinct_values": len(hist_all),
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} reasons={dict(reasons)}")
    print(f"values={n_vals} missing_255={hist_all[MISSING_OUT]} zero_share={stats['zero_share_of_valid_overall']} "
          f"sizes(min/median/max)={stats['values_per_sample_min_median_max']} "
          f"window_years={stats['window_years_min_median_max']}")
    print(f"window_start_decades={stats['window_first_year_histogram_by_decade']}")
    print(f"sources_in_windows={dict(sources_kept)}")
    if len(index_rows) < 100:
        raise SystemExit(f"only {len(index_rows)} stations kept; expected hundreds")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
