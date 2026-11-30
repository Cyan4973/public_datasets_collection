#!/usr/bin/env python3
"""Build little-endian float32 sap-flux-density samples, one per probe-depth channel and year.

Local files only. For each yearly zip:
  * locate the metadata and 10-minute members by listing the zip (the member
    path carries a '<year>/' directory; __MACOSX resource forks are ignored);
  * read the metadata and select every messvar whose varname_name is exactly
    'Stem sapflow detail', unit 'cm3/cm2/h', imp_name SFD_Inner_<n> or
    SFD_Outer_<n> (in the pinned release, that is every metadata row);
  * stream the 10-minute txt from inside the zip (never extracted);
  * missing-value policy: drop rows whose quality_flag is 'removed' or whose
    messval is NA/empty/non-finite (counted per sample); keep 'corrected/good'
    rows and the provider's 'interpolated/interpolated' gap-fill rows
    (counted per sample); any other valtype/quality_flag pair is fatal;
  * channels with fewer than MIN_VALUES kept values are skipped (logged);
  * sort by messtime, reject duplicate or off-lattice timestamps, and write
    messval as '<f4' (round-to-nearest from the decimal text; lossy cast from
    ~15-17 significant digits).

Usage: build_sfd.py <data_root> <recipe_dir>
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
import re
import shutil
import sys
import zipfile

DATASET_ID = "envidat_pfynwald_vpdrought_sapflux_density_f32"
SERIES_ID = "sap_flux_density_f32"
VARNAME = "Stem sapflow detail"
UNIT = "cm3/cm2/h"
IMP_RE = re.compile(r"SFD_(Inner|Outer)_(\d+)")
YEARS = ("2024", "2025")
MIN_VALUES = 144  # one day of 10-minute values
KEEP = {("corrected", "good"): "good", ("interpolated", "interpolated"): "interpolated"}
DROP = {("corrected", "removed")}
DATA_HEADER = "messvar_id,aggregation,messtime,messval,valtype,quality_flag"
DOMINANT_WARN = 0.25


def find_members(zf, year):
    names = [n for n in zf.namelist() if not n.startswith("__MACOSX/")]
    meta = [n for n in names if re.fullmatch(rf"{year}/pfynwald_vpdrought_sapflow_metadata_{year}\.txt", n)]
    data = [n for n in names if re.fullmatch(rf"{year}/pfynwald_vpdrought_sapflow_10Minutes_{year}\.txt", n)]
    if len(meta) != 1 or len(data) != 1:
        sys.exit(f"cannot locate members for {year}: meta={meta} data={data}")
    return meta[0], data[0]


def read_metadata(zf, name):
    with zf.open(name) as raw:
        rows = list(csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", newline="")))
    selected = {}
    for row in rows:
        if row["varname_name"] != VARNAME:
            continue
        m = IMP_RE.fullmatch(row["imp_name"])
        if row["varunit_symbol"] != UNIT or not m or row["species"] != "Pinus sylvestris":
            sys.exit(f"selected messvar {row['messvar_id']} breaks homogeneity: unit={row['varunit_symbol']!r} "
                     f"imp={row['imp_name']!r} species={row['species']!r}")
        if row["messvar_id"] in selected:
            sys.exit(f"duplicate messvar_id {row['messvar_id']} in {name}")
        row["depth"] = m.group(1).lower()
        selected[row["messvar_id"]] = row
    return rows, selected


def main() -> int:
    data_root = sys.argv[1]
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
        zpath = os.path.join(dl, f"pfynwald_vpdrought_sapflow_10Minutes_{year}.zip")
        y0 = datetime.datetime(int(year), 1, 1)
        slots_in_year = (datetime.datetime(int(year) + 1, 1, 1) - y0).days * 144
        with zipfile.ZipFile(zpath) as zf:
            meta_name, data_name = find_members(zf, year)
            meta_rows, sel = read_metadata(zf, meta_name)
            print(f"year={year} members={meta_name},{data_name} metadata_rows={len(meta_rows)} "
                  f"selected_sfd_messvars={len(sel)}", flush=True)
            slots = {m: array.array("i") for m in sel}
            vals = {m: array.array("d") for m in sel}
            kept_kind = {m: collections.Counter() for m in sel}
            dropped = {m: collections.Counter() for m in sel}
            other_rows = 0
            day_cache = {}
            n = 0
            with zf.open(data_name) as raw:
                fh = io.TextIOWrapper(raw, encoding="utf-8", newline="")
                header = fh.readline().rstrip("\r\n")
                if header != DATA_HEADER:
                    sys.exit(f"unexpected header {header!r}")
                for line in fh:
                    n += 1
                    parts = line.rstrip("\r\n").split(",")
                    if len(parts) != 6:
                        sys.exit(f"malformed row {n}: {line!r}")
                    mid = parts[0]
                    if mid not in sel:
                        other_rows += 1
                        continue
                    if parts[1] != "10 Minutes":
                        sys.exit(f"unexpected aggregation: {line!r}")
                    t = parts[2]
                    day = t[:10]
                    base = day_cache.get(day)
                    if base is None:
                        d = datetime.date.fromisoformat(day)
                        if d.year != int(year):
                            sys.exit(f"row outside file year: {line!r}")
                        base = (d - y0.date()).days * 144
                        day_cache[day] = base
                    if len(t) != 19 or t[10] != " " or t[13] != ":" or t[16:] != ":00" or t[15] != "0":
                        sys.exit(f"off-lattice messtime: {line!r}")
                    slot = base + int(t[11:13]) * 6 + int(t[14:16]) // 10
                    flag = (parts[4], parts[5].strip('"'))
                    sv = parts[3]
                    if flag in DROP:
                        dropped[mid]["removed_na" if sv == "NA" else "removed_numeric"] += 1
                        continue
                    if flag not in KEEP:
                        sys.exit(f"unexpected valtype/quality_flag {flag}: {line!r}")
                    if sv in ("NA", "", "NaN", "nan"):
                        dropped[mid]["na_unflagged"] += 1
                        continue
                    v = float(sv)
                    if not math.isfinite(v):
                        dropped[mid]["na_unflagged"] += 1
                        continue
                    slots[mid].append(slot)
                    vals[mid].append(v)
                    kept_kind[mid][KEEP[flag]] += 1
                    if n % 2_000_000 == 0:
                        print(f"  year={year} rows={n}", flush=True)
            print(f"year={year} data_rows={n} unselected_rows={other_rows}", flush=True)

            emitted = skipped = 0
            for mid in sorted(sel, key=int):
                meta = sel[mid]
                s, v = slots[mid], vals[mid]
                if len(s) < MIN_VALUES:
                    skipped += 1
                    print(f"  skip messvar={mid} ({meta['imp_name']} tree {meta['tree_id']}): "
                          f"{len(s)} kept values < {MIN_VALUES} (dropped={dict(dropped[mid])})")
                    continue
                if any(s[i] >= s[i + 1] for i in range(len(s) - 1)):
                    order = sorted(range(len(s)), key=s.__getitem__)
                    s = array.array("i", (s[i] for i in order))
                    v = array.array("d", (v[i] for i in order))
                for i in range(len(s) - 1):
                    if s[i] == s[i + 1]:
                        sys.exit(f"duplicate messtime for messvar {mid} slot {s[i]}")
                f32 = array.array("f", v)
                stored = f32.tolist()
                if sys.byteorder != "little":
                    f32.byteswap()
                payload = f32.tobytes()
                lo, hi = min(stored), max(stored)
                if lo == hi:
                    sys.exit(f"constant sample messvar={mid} year={year}")
                dom_val, dom_n = collections.Counter(stored).most_common(1)[0]
                dom_frac = dom_n / len(stored)
                fname = f"{year}_mv{mid}_tree{meta['tree_id']}_{meta['depth']}.bin"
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
                    "value_count": len(stored),
                    "year": int(year),
                    "messvar_id": int(mid),
                    "imp_name": meta["imp_name"],
                    "depth": meta["depth"],
                    "tree_id": meta["tree_id"],
                    "treatment": meta["treatment"],
                    "installation_name": meta["installation_name"],
                    "sensor_id": meta["sensor_id"],
                    "dbh_cm": meta["dbh"],
                    "first_messtime": first.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_messtime": last.strftime("%Y-%m-%d %H:%M:%S"),
                    "slots_in_year": slots_in_year,
                    "missing_slots": slots_in_year - len(stored),
                    "gap_runs": gaps,
                    "removed_rows_dropped": dropped[mid]["removed_na"] + dropped[mid]["removed_numeric"],
                    "removed_numeric_rows_dropped": dropped[mid]["removed_numeric"],
                    "na_unflagged_rows_dropped": dropped[mid]["na_unflagged"],
                    "interpolated_rows": kept_kind[mid]["interpolated"],
                    "negative_values": sum(1 for x in stored if x < 0),
                    "min": lo,
                    "max": hi,
                    "dominant_value": dom_val,
                    "dominant_value_fraction": round(dom_frac, 6),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                index_rows.append(row)
                emitted += 1
                warn = " WARN_dominant" if dom_frac > DOMINANT_WARN else ""
                print(f"  {fname} values={len(stored)} missing_slots={row['missing_slots']} "
                      f"removed={row['removed_rows_dropped']} interp={row['interpolated_rows']} "
                      f"neg={row['negative_values']} min={lo:.4f} max={hi:.4f} dominant={dom_frac:.4f}{warn}")
            summary["years"][year] = {
                "selected_messvars": len(sel), "emitted": emitted, "skipped_short": skipped,
                "data_rows": n, "unselected_rows": other_rows,
            }

    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fo:
        for row in index_rows:
            fo.write(json.dumps(row, ensure_ascii=False) + "\n")
    values = sorted(r["value_count"] for r in index_rows)
    summary.update({
        "sample_count": len(index_rows),
        "inner_samples": sum(1 for r in index_rows if r["depth"] == "inner"),
        "outer_samples": sum(1 for r in index_rows if r["depth"] == "outer"),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": sum(values),
        "median_values": values[len(values) // 2] if values else 0,
        "removed_rows_dropped": sum(r["removed_rows_dropped"] for r in index_rows),
        "interpolated_rows_kept": sum(r["interpolated_rows"] for r in index_rows),
        "negative_values": sum(r["negative_values"] for r in index_rows),
        "global_min": min((r["min"] for r in index_rows), default=None),
        "global_max": max((r["max"] for r in index_rows), default=None),
        "max_dominant_value_fraction": max((r["dominant_value_fraction"] for r in index_rows), default=0),
    })
    with open(os.path.join(log_dir, "build_summary.json"), "w", encoding="utf-8") as fo:
        json.dump(summary, fo, indent=2)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
