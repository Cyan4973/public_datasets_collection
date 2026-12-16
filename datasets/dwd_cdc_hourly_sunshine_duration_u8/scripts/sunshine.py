#!/usr/bin/env python3
"""Build DWD CDC hourly sunshine duration (SD_SO, minutes) electronic SONIe era, uint8.

Usage: sunshine.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/historical/*.zip.

Per station zip:
  * device intervals   Metadaten_Geraete_Stundensumme_Sonnenschein_<id>.txt
      a day is SONIe-eligible when at least one interval with Geraetetyp
      matching ^SONIe Sonnenenergie-Sensor( e<n>)?$ AND Messverfahren exactly
      'Sonnenscheindauer, elektr.' covers it, and no interval of any other
      device/method covers it (Campbell-Stokes, SCAPP, CSD3, pyranometers,
      'Gerätetyp unbekannt' are other regimes).
  * parameter intervals Metadaten_Parameter_sd_stunde_<id>.txt
      a day is SYNOP/UTC-eligible when an interval whose Datenquelle contains
      'SYNOP' and whose Zusatz-Info is exactly 'Stundenwerte in UTC' covers it,
      and no other data-source interval covers it (pre-2001 analog or
      first-generation MIRIAM/AFMS2 data are in true local solar time, WOZ).
  * produkt_sd_stunde_*.txt rows (STATIONS_ID;MESS_DATUM;QN_7;SD_SO;eor):
      kept when the day is eligible under both rules; MESS_DATUM must be
      strictly increasing; hour must be 03..20 (other hours dropped, counted);
      SD_SO -999 = missing, dropped and counted; every other value must be an
      exact integer 0..60, otherwise the whole station is excluded.
  * lattice guard: per calendar year of kept rows, if at least 50 values lie
      in 1..59 and fewer than 50% of them are off the 6-minute lattice, that
      station-year is dropped (Campbell-Stokes 0.1 h values mislabelled as
      electronic). Expected share off-lattice for 1-minute data is ~0.85.
  * station kept when >= 1000 values remain, >= 20 distinct values and no
      single value reaches 95%.
Output: one uint8 sample per station (native hourly order, no gap filling).
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

DATASET_ID = "dwd_cdc_hourly_sunshine_duration_u8"
SERIES_ID = "sunshine_minutes_u8"
SONIE = re.compile(r"^SONIe Sonnenenergie-Sensor( e\d+)?$")
SONIE_METHOD = "Sonnenscheindauer, elektr."
HEADER = "STATIONS_ID;MESS_DATUM;QN_7;SD_SO;eor"
MIN_VALUES = 1000
LATTICE_MIN_MID = 50
LATTICE_MIN_OFF = 0.5


def read_member(z: zipfile.ZipFile, prefix: str) -> str:
    names = [n for n in z.namelist() if n.startswith(prefix) and n.endswith(".txt")]
    if len(names) != 1:
        raise SystemExit(f"{z.filename}: expected one {prefix}*.txt, got {names}")
    return z.read(names[0]).decode("latin-1")


def device_intervals(text: str, name: str) -> list[tuple[str, str, str, str]]:
    lines = text.splitlines()
    if not lines[0].startswith("Stations_ID;Stationsname;"):
        raise SystemExit(f"{name}: device header {lines[0]!r}")
    out = []
    for line in lines[1:]:
        if not line.strip() or line.startswith("generiert"):
            continue
        f = line.split(";")
        if len(f) != 12 or f[10].strip() != "eor":
            raise SystemExit(f"{name}: device line with {len(f)} fields: {line!r}")
        von, bis = f[6].strip(), f[7].strip() or "99999999"
        if not (re.fullmatch(r"\d{8}", von) and re.fullmatch(r"\d{8}", bis)):
            raise SystemExit(f"{name}: device dates {line!r}")
        out.append((von, bis, f[8].strip(), f[9].strip()))
    return out


def param_intervals(text: str, name: str) -> list[tuple[str, str, str, str]]:
    lines = text.splitlines()
    if not lines[0].startswith("Stations_ID;Von_Datum;Bis_Datum;"):
        raise SystemExit(f"{name}: parameter header {lines[0]!r}")
    out = []
    for line in lines[1:]:
        if not line.strip() or line.startswith("Legende") or line.startswith("generiert"):
            continue
        f = line.split(";")
        if len(f) != 13 or f[11].strip() != "eor":
            raise SystemExit(f"{name}: parameter line with {len(f)} fields: {line!r}")
        if f[4].strip() != "SD_SO":
            continue
        von, bis = f[1].strip(), f[2].strip() or "99999999"
        if not (re.fullmatch(r"\d{8}", von) and re.fullmatch(r"\d{8}", bis)):
            raise SystemExit(f"{name}: parameter dates {line!r}")
        out.append((von, bis, f[7].strip(), f[8].strip()))
    return out


def process_zip(path: Path, sid: int, census: dict) -> dict:
    with zipfile.ZipFile(path) as z:
        dev = device_intervals(read_member(z, "Metadaten_Geraete_Stundensumme_Sonnenschein_"), path.name)
        par = param_intervals(read_member(z, "Metadaten_Parameter_sd_stunde_"), path.name)
        prod = read_member(z, "produkt_sd_stunde_")
    for _, _, g, m in dev:
        census["device"][f"{g} | {m}"] += 1
    for _, _, src, zi in par:
        census["parameter"][f"{src} | {zi}"] += 1
    sonie = [(a, b, g) for a, b, g, m in dev if SONIE.match(g) and m == SONIE_METHOD]
    other_dev = [(a, b) for a, b, g, m in dev if not (SONIE.match(g) and m == SONIE_METHOD)]
    synop = [(a, b) for a, b, src, zi in par if "SYNOP" in src and zi == "Stundenwerte in UTC"]
    other_par = [(a, b) for a, b, src, zi in par if not ("SYNOP" in src and zi == "Stundenwerte in UTC")]
    day_cache: dict[str, str | None] = {}

    def eligible(day: str) -> str | None:
        if day in day_cache:
            return day_cache[day]
        res = None
        variants = [g for a, b, g in sonie if a <= day <= b]
        if (variants and not any(a <= day <= b for a, b in other_dev)
                and any(a <= day <= b for a, b in synop) and not any(a <= day <= b for a, b in other_par)):
            res = variants[0]
        day_cache[day] = res
        return res

    lines = prod.splitlines()
    if lines[0].strip() != HEADER:
        raise SystemExit(f"{path.name}: product header {lines[0]!r}")
    st = collections.Counter()
    vals: list[int] = []
    years: list[str] = []
    variant_of: list[str] = []
    bad_values = collections.Counter()
    prev = ""
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split(";")
        if len(f) != 5 or f[4].strip() != "eor":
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
        var = eligible(ts[:8])
        if var is None:
            st["rows_not_sonie_synop"] += 1
            continue
        hh = int(ts[8:])
        if not 3 <= hh <= 20:
            st["rows_hour_outside_03_20"] += 1
            continue
        raw = f[3].strip()
        x = float(raw)
        if x == -999:
            st["rows_missing_-999"] += 1
            continue
        if x != int(x) or not 0 <= x <= 60:
            bad_values[raw] += 1
            continue
        vals.append(int(x))
        years.append(ts[:4])
        variant_of.append(var)
    info = {"stats": dict(st), "first": None, "last": None}
    if bad_values:
        info["excluded"] = f"values off the integer 0..60 lattice: {dict(bad_values.most_common(10))}"
        return info
    # lattice guard per calendar year
    per_year = collections.defaultdict(lambda: [0, 0])
    for v, y in zip(vals, years):
        if 0 < v < 60:
            per_year[y][0] += 1
            if v % 6:
                per_year[y][1] += 1
    drop_years = sorted(y for y, (mid, off) in per_year.items()
                        if mid >= LATTICE_MIN_MID and off / mid < LATTICE_MIN_OFF)
    if drop_years:
        keep = [y not in drop_years for y in years]
        st["rows_dropped_lattice_years"] = len(vals) - sum(keep)
        vals = [v for v, k in zip(vals, keep) if k]
        variant_of = [g for g, k in zip(variant_of, keep) if k]
        years = [y for y, k in zip(years, keep) if k]
    info["lattice_dropped_years"] = drop_years
    info["stats"] = dict(st)
    info["values"] = vals
    info["variants"] = variant_of
    info["years"] = (years[0], years[-1]) if years else None
    if len(vals) < MIN_VALUES:
        info["excluded"] = f"only {len(vals)} SONIe/SYNOP-UTC values (< {MIN_VALUES})"
        return info
    c = collections.Counter(vals)
    if len(c) < 20 or c.most_common(1)[0][1] >= 0.95 * len(vals):
        info["excluded"] = f"degenerate: {len(c)} distinct, top share {c.most_common(1)[0][1] / len(vals):.3f}"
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
    census = {"device": collections.Counter(), "parameter": collections.Counter()}
    variant_stats = collections.defaultdict(collections.Counter)
    hist_all = collections.Counter()
    index_rows = []
    excluded = {}
    lattice_drops = {}
    totals = collections.Counter()
    for row in plan:
        name, sid_s, st_name, land = row[0], row[3], row[4], row[5]
        sid = int(sid_s)
        info = process_zip(dl / "historical" / name, sid, census)
        for k, v in info["stats"].items():
            totals[k] += v
        if info.get("lattice_dropped_years"):
            lattice_drops[sid_s] = info["lattice_dropped_years"]
        if "excluded" in info:
            excluded[sid_s] = info["excluded"]
            print(f"exclude station {sid_s} {st_name}: {info['excluded']}")
            continue
        vals = info["values"]
        data = bytes(vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid_s}.bin"
        (root / rel).write_bytes(data)
        c = collections.Counter(vals)
        hist_all.update(c)
        for v, g in zip(vals, info["variants"]):
            vs = variant_stats[g]
            vs["n"] += 1
            if v == 0:
                vs["zero"] += 1
            elif v == 60:
                vs["sixty"] += 1
            else:
                vs["mid"] += 1
                if v % 6:
                    vs["mid_off6"] += 1
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "sha256": hashlib.sha256(data).hexdigest(),
            "station_id": sid_s,
            "station_name": st_name,
            "bundesland": land,
            "source_zip": name,
            "first_year": info["years"][0],
            "last_year": info["years"][1],
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(c),
            "zero_fraction": round(c[0] / len(vals), 6),
            "sixty_fraction": round(c[60] / len(vals), 6),
            "sonie_variants": sorted(set(info["variants"])),
            "rows_missing_dropped": info["stats"].get("rows_missing_-999", 0),
            "rows_hour_outside_dropped": info["stats"].get("rows_hour_outside_03_20", 0),
            "rows_lattice_year_dropped": info["stats"].get("rows_dropped_lattice_years", 0),
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    n_vals = sum(r["value_count"] for r in index_rows)
    stats = {
        "stations_planned": len(plan),
        "stations_kept": len(index_rows),
        "stations_excluded": excluded,
        "lattice_dropped_station_years": lattice_drops,
        "row_totals": dict(totals),
        "values_kept": n_vals,
        "bytes_kept": n_vals,
        "zero_fraction": round(hist_all[0] / n_vals, 6) if n_vals else None,
        "sixty_fraction": round(hist_all[60] / n_vals, 6) if n_vals else None,
        "max_station_zero_fraction": max((r["zero_fraction"] for r in index_rows), default=None),
        "value_histogram": {str(k): hist_all[k] for k in sorted(hist_all)},
        "sonie_variant_stats": {g: dict(v) for g, v in sorted(variant_stats.items())},
        "device_census": dict(census["device"].most_common()),
        "parameter_census": dict(census["parameter"].most_common()),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"zero_fraction={stats['zero_fraction']} max_station_zero_fraction={stats['max_station_zero_fraction']}")
    for g, v in sorted(variant_stats.items()):
        print(f"variant {g!r}: n={v['n']} zero={v['zero'] / v['n']:.3f} sixty={v['sixty'] / v['n']:.3f} "
              f"mid_off6={v['mid_off6'] / max(v['mid'], 1):.3f}")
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
