#!/usr/bin/env python3
"""Build KNMI hourly horizontal visibility (VV code) per station-decade, uint8.

Usage: vv.py build <data_root>

Local files only: downloads/<id>/plan.tsv and downloads/<id>/uurgeg_2011-2020/*.zip.

Per zip (one member uurgeg_<STN>_2011-2020.txt, latin-1):
  * the column header is the single line starting with '# STN,'; columns are
    taken by name after stripping whitespace (VV is located by name, never by a
    fixed index). Every non-empty line after it is a data row.
  * every data row must have exactly len(columns) comma-separated fields, STN
    equal to the zip's station, an 8-digit YYYYMMDD and an integer HH in 1..24;
    (YYYYMMDD, HH) must be strictly increasing (all fatal otherwise).
  * VV is whitespace-stripped:
      ''                               -> blank hour, dropped and counted
      integer in 0..50 or 56..89       -> kept, in file (time) order
      other integer 0..99 (51..55, 90..99, off the KNMI code lattice)
                                       -> dropped and counted as invalid;
                                          more than MAX_INVALID per file fatal
      anything else (non-digit, > 2 digits) -> fatal
    (The 2011-2020 files carry four isolated '51' and one '98' among ~2.9M
    values; they are treated like missing observations, never remapped.)
  * no gap filling and no sentinel: samples are the reported VV hours of the
    station-decade concatenated in time order.
  * a station-decade is kept when >= 1000 values remain, >= 5 distinct codes
    occur and no single code reaches 80% of its values; otherwise it is
    excluded and the reason recorded (stations without a visibility sensor
    ship VV entirely blank).
Output: samples/<id>/visibility_vv_code_u8/station_<STN>_2011-2020.bin
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import zipfile
from pathlib import Path

DATASET_ID = "knmi_uurgeg_hourly_visibility_vv_code_u8"
SERIES_ID = "visibility_vv_code_u8"
DECADE = "2011-2020"
VALID = set(range(0, 51)) | set(range(56, 90))
MIN_VALUES = 1000
MIN_DISTINCT = 5
MAX_TOP_SHARE = 0.80
MAX_INVALID = 3


def process_zip(path: Path, stn: str) -> dict:
    with zipfile.ZipFile(path) as z:
        members = z.namelist()
        if len(members) != 1:
            raise SystemExit(f"{path.name}: members {members}")
        text = z.read(members[0]).decode("latin-1")
    lines = text.splitlines()
    hdr = [i for i, l in enumerate(lines) if l.startswith("# STN,")]
    if len(hdr) != 1:
        raise SystemExit(f"{path.name}: {len(hdr)} '# STN,' header lines")
    cols = [c.strip() for c in lines[hdr[0]][1:].split(",")]
    if cols[:3] != ["STN", "YYYYMMDD", "HH"] or cols.count("VV") != 1:
        raise SystemExit(f"{path.name}: column header {cols}")
    vi = cols.index("VV")
    ncol = len(cols)
    vals = bytearray()
    rows = blank = invalid = 0
    prev = ("", 0)
    first = last = None
    for line in lines[hdr[0] + 1:]:
        if not line.strip():
            continue
        f = line.split(",")
        if len(f) != ncol:
            raise SystemExit(f"{path.name}: row with {len(f)} fields: {line!r}")
        if f[0].strip() != stn:
            raise SystemExit(f"{path.name}: station {f[0]!r} != {stn}")
        day = f[1].strip()
        hh = int(f[2])
        if len(day) != 8 or not day.isdigit() or not 1 <= hh <= 24:
            raise SystemExit(f"{path.name}: timestamp {day!r} {hh}")
        key = (day, hh)
        if key <= prev:
            raise SystemExit(f"{path.name}: timestamps not strictly increasing at {key} after {prev}")
        prev = key
        rows += 1
        v = f[vi].strip()
        if v == "":
            blank += 1
            continue
        if not v.isdigit() or len(v) > 2:
            raise SystemExit(f"{path.name}: non-code VV {v!r} at {day} {hh}")
        if int(v) not in VALID:
            invalid += 1
            print(f"{path.name}: off-lattice VV {v!r} at {day} {hh} dropped")
            if invalid > MAX_INVALID:
                raise SystemExit(f"{path.name}: more than {MAX_INVALID} off-lattice VV values")
            continue
        vals.append(int(v))
        stamp = f"{day}{hh:02d}"
        if first is None:
            first = stamp
        last = stamp
    info = {"rows": rows, "blank": blank, "invalid": invalid, "values": bytes(vals), "first": first, "last": last}
    n = len(vals)
    if n < MIN_VALUES:
        info["excluded"] = f"only {n} VV values (< {MIN_VALUES}); {blank} of {rows} hours blank"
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
    hist = collections.Counter()
    index_rows = []
    excluded = {}
    totals = collections.Counter()
    for name, stn, sname, *_ in plan:
        info = process_zip(dl / "uurgeg_2011-2020" / name, stn)
        totals["rows"] += info["rows"]
        totals["blank_dropped"] += info["blank"]
        totals["invalid_dropped"] += info["invalid"]
        if "excluded" in info:
            excluded[stn] = info["excluded"]
            totals["values_in_excluded_stations"] += len(info["values"])
            continue
        data = info["values"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{stn}_{DECADE}.bin"
        (root / rel).write_bytes(data)
        c = collections.Counter(data)
        hist.update(c)
        n = len(data)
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
            "station_id": stn,
            "station_name": sname,
            "decade": DECADE,
            "source_zip": name,
            "first_kept_yyyymmddhh": info["first"],
            "last_kept_yyyymmddhh": info["last"],
            "rows_total": info["rows"],
            "rows_blank_vv_dropped": info["blank"],
            "rows_invalid_vv_dropped": info["invalid"],
            "min": min(data),
            "max": max(data),
            "distinct_values": len(c),
            "top_value": c.most_common(1)[0][0],
            "top_value_share": round(c.most_common(1)[0][1] / n, 6),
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
        "value_histogram": {str(k): hist[k] for k in sorted(hist)},
        "top_value_share_overall": round(max(hist.values()) / n_vals, 6) if n_vals else None,
        "max_station_top_value_share": max((r["top_value_share"] for r in index_rows), default=None),
    }
    (filt / "ingest_stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"stations_kept={len(index_rows)} excluded={len(excluded)} values={n_vals} "
          f"sizes(min/median/max)={stats['values_per_sample_min_median_max']}")
    print(f"row_totals={dict(totals)}")
    print(f"excluded={excluded}")
    print(f"value_histogram={stats['value_histogram']}")
    print(f"top_share_overall={stats['top_value_share_overall']} max_station_top_share={stats['max_station_top_value_share']}")
    if len(index_rows) < 20:
        raise SystemExit(f"only {len(index_rows)} station-decades kept; expected ~30+")
    return 0


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] != "build":
        print(__doc__, file=sys.stderr)
        return 2
    return build(Path(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
