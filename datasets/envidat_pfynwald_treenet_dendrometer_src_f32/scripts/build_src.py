#!/usr/bin/env python3
"""Build little-endian float32 stem-radius-change samples, one per tree-year.

Local files only. For each yearly zip:
  * read the metadata txt and select the messvar_ids whose varname_name is
    exactly 'Stem dendrometer signal, point automatic' (TWD and accumulated
    growth are derived from this signal and are not selected);
  * stream the 10-minute txt from inside the zip (never extracted) and keep
    the rows of the selected messvar_ids;
  * drop rows whose messval is NA/empty/non-finite (counted), keep every
    other published LM value including QC-corrected and gap-filled rows
    (counted per sample);
  * skip tree-years with fewer than MIN_VALUES (1008 = 7 days) values;
  * sort by messtime, reject duplicate timestamps and off-lattice times,
    and write messval as '<f4' (round-to-nearest from the decimal text).

Usage: build_src.py <data_root> <recipe_dir>
"""
import array
import collections
import csv
import datetime
import hashlib
import io
import json
import math
import os
import shutil
import sys
import zipfile

DATASET_ID = "envidat_pfynwald_treenet_dendrometer_src_f32"
SERIES_ID = "stem_radius_change_f32"
VARNAME = "Stem dendrometer signal, point automatic"
YEARS = ("2024", "2025")
DOMINANT_WARN = 0.25
MIN_VALUES = 1008  # 7 days of 10-min values; shorter tree-years are stubs (e.g. a sensor installed on 31 Dec)


def members(year):
    base = f"pfynwald_vpdrought_dendrometer_{year}/pfynwald_vpdrought_dendrometer_"
    return base + f"metadata_{year}.txt", base + f"10Minutes_{year}.txt"


def read_metadata(zf, name):
    with zf.open(name) as raw:
        rows = list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline="")))
    selected = {}
    for row in rows:
        if row["varname_name"] != VARNAME:
            continue
        if row["varunit_symbol"] != "µm" or row["varvpos"] != "1.5" or row["species"] != "Pinus sylvestris":
            sys.exit(f"selected messvar {row['messvar_id']} breaks homogeneity: "
                     f"unit={row['varunit_symbol']!r} vpos={row['varvpos']!r} species={row['species']!r}")
        if row["messvar_id"] in selected:
            sys.exit(f"duplicate messvar_id {row['messvar_id']} in {name}")
        selected[row["messvar_id"]] = row
    return rows, selected


def main() -> int:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    log_dir = os.path.join(data_root, "logs", DATASET_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(log_dir, exist_ok=True)

    index_rows = []
    summary = {"years": {}}
    for year in YEARS:
        zpath = os.path.join(dl, f"pfynwald_vpdrought_dendrometer_{year}.zip")
        meta_name, data_name = members(year)
        y0 = datetime.datetime(int(year), 1, 1)
        slots_in_year = ((datetime.datetime(int(year) + 1, 1, 1) - y0).days) * 144
        with zipfile.ZipFile(zpath) as zf:
            meta_rows, sel = read_metadata(zf, meta_name)
            print(f"year={year} metadata_rows={len(meta_rows)} selected_src_messvars={len(sel)}", flush=True)
            slots = {m: array.array("i") for m in sel}
            vals = {m: array.array("d") for m in sel}
            flags = {m: collections.Counter() for m in sel}
            na_rows = collections.Counter()
            other_rows = 0
            day_cache = {}
            with zf.open(data_name) as raw:
                fh = io.TextIOWrapper(raw, encoding="utf-8", newline="")
                header = fh.readline().rstrip("\r\n")
                if header != "messvar_id,variable,aggregation,messtime,messval,unit,valtype,quality_flag":
                    sys.exit(f"unexpected header {header!r}")
                n = 0
                for line in fh:
                    n += 1
                    parts = line.rstrip("\r\n").split(",", 7)
                    mid = parts[0]
                    if mid not in sel:
                        other_rows += 1
                        continue
                    if parts[1] != "value" or parts[2] != "10min" or parts[5] != "um":
                        sys.exit(f"selected messvar {mid} has unexpected row: {line!r}")
                    t = parts[3]
                    day = t[:10]
                    base = day_cache.get(day)
                    if base is None:
                        d = datetime.date.fromisoformat(day)
                        if d.year != int(year):
                            sys.exit(f"row outside file year: {line!r}")
                        base = (d - y0.date()).days * 144
                        day_cache[day] = base
                    if len(t) != 19 or t[10] != " " or t[17:] != "00" or t[15] != "0":
                        sys.exit(f"off-lattice messtime: {line!r}")
                    slot = base + int(t[11:13]) * 6 + int(t[14:16]) // 10
                    sv = parts[4]
                    if sv in ("NA", "", "NaN", "nan"):
                        na_rows[mid] += 1
                        continue
                    v = float(sv)
                    if not math.isfinite(v):
                        na_rows[mid] += 1
                        continue
                    slots[mid].append(slot)
                    vals[mid].append(v)
                    flags[mid][(parts[6], parts[7].strip('"'))] += 1
                    if n % 2_000_000 == 0:
                        print(f"  year={year} rows={n}", flush=True)
            print(f"year={year} data_rows={n} unselected_rows={other_rows}", flush=True)

            emitted = 0
            skipped = []
            for mid in sorted(sel, key=int):
                meta = sel[mid]
                s, v = slots[mid], vals[mid]
                if len(s) < MIN_VALUES:
                    print(f"  skip messvar={mid}: only {len(s)} published values < {MIN_VALUES} "
                          f"(na_rows={na_rows[mid]})")
                    skipped.append({"year": int(year), "messvar_id": int(mid), "values": len(s)})
                    continue
                order = range(len(s))
                if any(s[i] >= s[i + 1] for i in range(len(s) - 1)):
                    order = sorted(range(len(s)), key=s.__getitem__)
                s = array.array("i", (s[i] for i in order))
                v = array.array("d", (v[i] for i in order))
                for i in range(len(s) - 1):
                    if s[i] == s[i + 1]:
                        sys.exit(f"duplicate messtime for messvar {mid} slot {s[i]}")
                f32 = array.array("f", v)
                if sys.byteorder != "little":
                    f32.byteswap()
                payload = f32.tobytes()
                if sys.byteorder != "little":
                    f32.byteswap()
                stored = f32.tolist()
                lo, hi = min(stored), max(stored)
                if lo == hi:
                    sys.exit(f"constant sample messvar={mid} year={year}")
                dom_val, dom_n = collections.Counter(stored).most_common(1)[0]
                dom_frac = dom_n / len(stored)
                fill = sum(c for (vt, qf), c in flags[mid].items() if "fill" in qf)
                corrected = sum(c for (vt, qf), c in flags[mid].items() if vt != "observed")
                fname = f"{year}_mv{mid}_tree{meta['tree_id']}.bin"
                rel = os.path.join("samples", DATASET_ID, SERIES_ID, fname)
                with open(os.path.join(data_root, rel), "wb") as fo:
                    fo.write(payload)
                gaps = sum(1 for i in range(len(s) - 1) if s[i + 1] - s[i] > 1)
                first = y0 + datetime.timedelta(minutes=10 * s[0])
                last = y0 + datetime.timedelta(minutes=10 * s[-1])
                row = {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "endianness": "little",
                    "float_format": "ieee754",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": len(f32),
                    "year": int(year),
                    "messvar_id": int(mid),
                    "imp_name": meta["imp_name"],
                    "tree_id": meta["tree_id"],
                    "treatment": meta["treatment"],
                    "installation_name": meta["installation_name"],
                    "sensor_id": meta["sensor_id"],
                    "first_messtime": first.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_messtime": last.strftime("%Y-%m-%d %H:%M:%S"),
                    "slots_in_year": slots_in_year,
                    "missing_slots": slots_in_year - len(f32),
                    "gap_runs": gaps,
                    "na_rows_dropped": na_rows[mid],
                    "corrected_rows": corrected,
                    "fill_rows": fill,
                    "min": lo,
                    "max": hi,
                    "dominant_value": dom_val,
                    "dominant_value_fraction": round(dom_frac, 6),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                index_rows.append(row)
                emitted += 1
                warn = " WARN_dominant" if dom_frac > DOMINANT_WARN else ""
                print(f"  {fname} values={len(f32)} missing_slots={row['missing_slots']} "
                      f"fill={fill} corrected={corrected} na={na_rows[mid]} min={lo:.3f} max={hi:.3f} "
                      f"dominant={dom_frac:.4f}{warn}")
            summary["years"][year] = {
                "selected_messvars": len(sel), "emitted": emitted, "data_rows": n,
                "unselected_rows": other_rows, "skipped_short": skipped,
            }

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fo:
        for row in index_rows:
            fo.write(json.dumps(row, ensure_ascii=False) + "\n")
    values = sorted(r["value_count"] for r in index_rows)
    summary.update({
        "sample_count": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(values),
        "median_values": values[len(values) // 2] if values else 0,
        "fill_rows": sum(r["fill_rows"] for r in index_rows),
        "corrected_rows": sum(r["corrected_rows"] for r in index_rows),
        "na_rows_dropped": sum(r["na_rows_dropped"] for r in index_rows),
        "max_dominant_value_fraction": max((r["dominant_value_fraction"] for r in index_rows), default=0),
    })
    with open(os.path.join(log_dir, "build_summary.json"), "w", encoding="utf-8") as fo:
        json.dump(summary, fo, indent=2)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
