#!/usr/bin/env python3
"""Build float32 FRP samples from the pinned FIRMS MODIS yearly country zips.

Usage: build_frp.py <recipe_dir> <data_dir>

One sample = the complete `frp` column of one country-year CSV member
(modis/<yyyy>/modis_<yyyy>_<Country>.csv) in file order, for every member with
at least ROW_FLOOR detection rows whose version is the pinned "6.2". Every row
of a member must carry the same version string as its first row (members with
another version, e.g. the small "6.03" reprocessed members, are excluded whole
and listed in ingest_stats.json). Every row of every member (emitted or not)
must also carry instrument "MODIS", satellite Terra/Aqua, an
acq_date inside the zip year, a type code 0-3, and an frp text on the
0.1 MW decimal lattice; any violation is fatal. The source carries a handful
of negative FRP values (4 rows in 2001-2017, background-subtraction
artifacts of the MODIS FRP retrieval); they are kept verbatim and counted in
the index (negative_count). Negative zero is rejected.
"""
from __future__ import annotations

import array
import csv
import io
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

DATASET_ID = "nasa_firms_modis_c61_country_fire_radiative_power_f32"
SERIES_ID = "modis_fire_radiative_power_mw_f32"
ROW_FLOOR = 5000
PINNED_VERSION = "6.2"
EXPECTED_HEADER = [
    "latitude", "longitude", "brightness", "scan", "track", "acq_date", "acq_time",
    "satellite", "instrument", "confidence", "version", "bright_t31", "frp",
    "daynight", "type",
]
FRP_COL = EXPECTED_HEADER.index("frp")
VERSION_COL = EXPECTED_HEADER.index("version")
INSTRUMENT_COL = EXPECTED_HEADER.index("instrument")
SATELLITE_COL = EXPECTED_HEADER.index("satellite")
DATE_COL = EXPECTED_HEADER.index("acq_date")
TYPE_COL = EXPECTED_HEADER.index("type")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+$")
FRP_RE = re.compile(r"^(?:0|[1-9][0-9]*)(?:\.[0-9])?$")
NEG_FRP_RE = re.compile(r"^-(?:(?:[1-9][0-9]*)(?:\.[0-9])?|0\.[1-9])$")
SATELLITES = {"Terra", "Aqua"}
TYPES = {"0", "1", "2", "3"}


def load_resources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "scripts" / "resources.tsv", encoding="ascii") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for row in reader:
            rows.append({k: (v if k == "zip_md5" else int(v)) for k, v in row.items()})
    return rows


def parse_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, year: int) -> tuple[array.array, str, dict]:
    values = array.array("f")
    sats = {s: 0 for s in sorted(SATELLITES)}
    types = {t: 0 for t in sorted(TYPES)}
    year_prefix = f"{year}-"
    member_version = None
    with zf.open(info) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline=""))
        header = next(reader)
        if header != EXPECTED_HEADER:
            raise SystemExit(f"{info.filename}: unexpected header {header}")
        for lineno, row in enumerate(reader, start=2):
            if len(row) != 15:
                raise SystemExit(f"{info.filename}:{lineno}: {len(row)} fields")
            if member_version is None:
                member_version = row[VERSION_COL]
                if not VERSION_RE.match(member_version):
                    raise SystemExit(f"{info.filename}:{lineno}: malformed version {member_version!r}")
            elif row[VERSION_COL] != member_version:
                raise SystemExit(f"{info.filename}:{lineno}: version {row[VERSION_COL]!r} differs from "
                                 f"the member's first-row version {member_version!r}")
            if row[INSTRUMENT_COL] != "MODIS":
                raise SystemExit(f"{info.filename}:{lineno}: instrument {row[INSTRUMENT_COL]!r}")
            sat = row[SATELLITE_COL]
            if sat not in SATELLITES:
                raise SystemExit(f"{info.filename}:{lineno}: satellite {sat!r}")
            if not row[DATE_COL].startswith(year_prefix):
                raise SystemExit(f"{info.filename}:{lineno}: acq_date {row[DATE_COL]!r} outside {year}")
            typ = row[TYPE_COL]
            if typ not in TYPES:
                raise SystemExit(f"{info.filename}:{lineno}: type {typ!r}")
            frp = row[FRP_COL]
            if not (FRP_RE.match(frp) or NEG_FRP_RE.match(frp)):
                raise SystemExit(f"{info.filename}:{lineno}: frp {frp!r} is not a 0.1-lattice decimal")
            values.append(float(frp))
            sats[sat] += 1
            types[typ] += 1
    return values, member_version, {"satellite_counts": sats, "type_counts": types}


def main() -> int:
    recipe_dir = Path(sys.argv[1]).resolve()
    data_dir = Path(sys.argv[2]).resolve()
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('f').tobytes()")
    if array.array("f").itemsize != 4:
        raise SystemExit("array('f') is not 4 bytes on this host")
    downloads = data_dir / "downloads" / DATASET_ID
    sample_root = data_dir / "samples" / DATASET_ID
    series_dir = sample_root / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    filtered_dir = data_dir / "filtered" / DATASET_ID
    for d in (sample_root, index_dir, filtered_dir):
        if d.exists():
            shutil.rmtree(d)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True)
    filtered_dir.mkdir(parents=True)

    index_rows: list[dict] = []
    stats = {"dataset_id": DATASET_ID, "row_floor": ROW_FLOOR, "pinned_version": PINNED_VERSION, "years": {}}
    for res in load_resources(recipe_dir):
        year = res["year"]
        zpath = downloads / f"modis_{year}_all_countries.zip"
        if not zpath.is_file() or zpath.stat().st_size != res["zip_bytes"]:
            raise SystemExit(f"missing or wrong-size local zip {zpath}; run download.sh first")
        ystats = {"negative_rows": [], "members": 0, "rows": 0, "emitted": 0, "emitted_rows": 0, "below_floor": {}, "other_version": {}}
        with zipfile.ZipFile(zpath) as zf:
            infos = [i for i in zf.infolist() if i.filename.endswith(".csv")]
            if len(infos) != res["csv_members"]:
                raise SystemExit(f"{zpath}: {len(infos)} CSV members, expected {res['csv_members']}")
            for info in infos:
                member = info.filename.rsplit("/", 1)[1]
                country = member[len(f"modis_{year}_"):-len(".csv")]
                values, version, extra = parse_member(zf, info, year)
                n = len(values)
                ystats["members"] += 1
                ystats["rows"] += n
                if version is not None and version != PINNED_VERSION:
                    ystats["other_version"][country] = {"version": version, "rows": n}
                    continue
                if n < ROW_FLOOR:
                    ystats["below_floor"][country] = n
                    continue
                vmin, vmax = min(values), max(values)
                for k, v in enumerate(values):
                    if v < 0.0:
                        ystats["negative_rows"].append({"country": country, "data_row": k + 1, "frp": v})
                if vmin == vmax:
                    raise SystemExit(f"{info.filename}: constant frp series")
                out = series_dir / f"modis_{year}_{country}.bin"
                data = values.tobytes()
                out.write_bytes(data)
                ystats["emitted"] += 1
                ystats["emitted_rows"] += n
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": str(out.relative_to(data_dir)),
                    "numeric_kind": "float",
                    "bit_width": 32,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(data),
                    "value_count": n,
                    "year": year,
                    "country": country,
                    "source_zip": zpath.name,
                    "source_member": info.filename,
                    "version": PINNED_VERSION,
                    "min": vmin,
                    "max": vmax,
                    "zero_count": sum(1 for v in values if v == 0.0),
                    "negative_count": sum(1 for v in values if v < 0.0),
                    **extra,
                })
        stats["years"][str(year)] = ystats
        print(f"year={year} members={ystats['members']} rows={ystats['rows']} "
              f"emitted={ystats['emitted']} emitted_rows={ystats['emitted_rows']} "
              f"other_version={ystats['other_version']} negative_rows={ystats['negative_rows']}", flush=True)

    with open(index_dir / "samples.jsonl", "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    counts = sorted(r["value_count"] for r in index_rows)
    median = counts[len(counts) // 2] if counts else 0
    stats.update({"sample_count": len(index_rows), "total_values": total_values,
                  "total_size_bytes": total_bytes, "median_values": median})
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"sample_count={len(index_rows)} total_values={total_values} total_size_bytes={total_bytes} median_values={median}")
    if not index_rows:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
