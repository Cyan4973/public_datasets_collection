#!/usr/bin/env python3
"""USGS ENHD (E2NHDPlusV2 / NWM v2.1 network attributes, ver. 2.0) builder.

Pure standard library, local files only. Curl (download.sh) fetches the
bytes; this module only parses what curl fetched.

Subcommands
  check-header  validate the first line of the downloaded CSV (download.sh)
  build         stream the CSV row by row, group totdasqkm / pathlength
                cells by vpuid in source row order, emit LE float64 samples

Missing-value policy (shared with scripts/enhd_verify.py):
  * a cell that is empty, whitespace or "NA" is dropped (counted "empty")
  * a cell that parses to a non-finite double is dropped ("nonfinite")
  * a cell that parses to a negative double (e.g. -9999 sentinel) is dropped
    ("negative")
  * a cell that does not parse as a double is fatal
  * exact 0 is kept (headwater / terminal / isolated flowlines)
  * each series drops its own cells independently
  * rows whose vpuid is empty / NA are dropped whole (counted); a non-empty
    vpuid outside the 21 documented VPUs is fatal
  * more than MAX_DROP_FRACTION dropped cells in any (series, VPU) is fatal
Values are float(text) packed as IEEE-754 little-endian doubles, no rounding.
"""
import argparse
import array
import collections
import csv
import hashlib
import json
import math
import os
import struct
import sys

DATASET_ID = "usgs_enhd_nhdplusv2_flowline_drainage_area_pathlength_f64"
CSV_NAME = "enhd_nhdplusatts.csv"
EXPECTED_HEADER = (
    "comid,tocomid,fcode,lengthkm,reachcode,frommeas,tomeas,areasqkm,arbolatesu,"
    "terminalpa,hydroseq,levelpathi,pathlength,dnlevelpat,dnhydroseq,totdasqkm,"
    "terminalfl,streamleve,streamorde,vpuin,vpuout,wbareatype,slope,slopelenkm,"
    "ftype,gnis_name,gnis_id,wbareacomi,hwnodesqkm,rpuid,vpuid,roughness"
)
VPUS = ["01", "02", "03N", "03S", "03W", "04", "05", "06", "07", "08", "09",
        "10L", "10U", "11", "12", "13", "14", "15", "16", "17", "18"]
# series id -> source column
SERIES = {
    "enhd_totdasqkm_f64": "totdasqkm",
    "enhd_pathlength_f64": "pathlength",
}
MAX_DROP_FRACTION = 0.25
MIN_VALUES = 1000
MIN_DISTINCT = 100
MAX_TOP_SHARE = 0.80
MISSING_TOKENS = {"", "NA"}

csv.field_size_limit(1 << 20)


def classify(cell):
    """Return (value or None, reason). Fatal on unparsable text."""
    s = cell.strip()
    if s in MISSING_TOKENS:
        return None, "empty"
    try:
        v = float(s)
    except ValueError:
        raise SystemExit(f"unparsable numeric cell {cell!r}")
    if not math.isfinite(v):
        return None, "nonfinite"
    if v < 0:
        return None, "negative"
    return v, "kept"


def paths_for(repo_root, data_dir):
    base = os.path.join(repo_root, data_dir)
    return {
        "csv": os.path.join(base, "downloads", DATASET_ID, CSV_NAME),
        "samples": os.path.join(base, "samples", DATASET_ID),
        "index": os.path.join(base, "index", DATASET_ID),
        "filtered": os.path.join(base, "filtered", DATASET_ID),
        "base": base,
    }


def cmd_check_header(args):
    with open(args.path, "rb") as f:
        first = f.readline(1 << 16)
    line = first.decode("utf-8").rstrip("\r\n")
    if line != EXPECTED_HEADER:
        raise SystemExit(f"unexpected CSV header: {line[:300]!r}")
    print("csv_header_ok")


def stats_of(values):
    data = values.tobytes()
    n = len(values)
    counts = collections.Counter(data[i:i + 8] for i in range(0, len(data), 8))
    top_bytes, top_n = counts.most_common(1)[0]
    f32_exact = sum(1 for v in values if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    integer = sum(1 for v in values if v == int(v))
    zero = sum(1 for v in values if v == 0.0)
    return {
        "distinct_values": len(counts),
        "top_value": struct.unpack("<d", top_bytes)[0],
        "top_value_share": round(top_n / n, 6),
        "float32_exact_fraction": round(f32_exact / n, 6),
        "integer_fraction": round(integer / n, 6),
        "zero_count": zero,
        "min": min(values),
        "max": max(values),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def cmd_build(args):
    p = paths_for(args.repo_root, args.data_dir)
    if not os.path.isfile(p["csv"]):
        raise SystemExit(f"missing download {p['csv']}")
    arrays = {s: {v: array.array("d") for v in VPUS} for s in SERIES}
    drops = {s: {v: collections.Counter() for v in VPUS} for s in SERIES}
    rows_per_vpu = collections.Counter()
    dropped_rows_no_vpu = 0
    total_rows = 0
    with open(p["csv"], newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        if ",".join(header) != EXPECTED_HEADER:
            raise SystemExit("unexpected CSV header")
        ncol = len(header)
        col = {name: i for i, name in enumerate(header)}
        ivpu = col["vpuid"]
        icols = {s: col[c] for s, c in SERIES.items()}
        for row in reader:
            total_rows += 1
            if len(row) != ncol:
                raise SystemExit(f"row {total_rows} has {len(row)} fields, expected {ncol}")
            vpu = row[ivpu].strip()
            if vpu in MISSING_TOKENS:
                dropped_rows_no_vpu += 1
                continue
            if vpu not in arrays["enhd_totdasqkm_f64"]:
                raise SystemExit(f"row {total_rows}: undocumented vpuid {vpu!r}")
            rows_per_vpu[vpu] += 1
            for s, i in icols.items():
                v, why = classify(row[i])
                if v is None:
                    drops[s][vpu][why] += 1
                else:
                    arrays[s][vpu].append(v)
    print(f"csv_rows={total_rows} rows_without_vpuid={dropped_rows_no_vpu}")

    index_rows = []
    os.makedirs(p["index"], exist_ok=True)
    os.makedirs(p["filtered"], exist_ok=True)
    for s in SERIES:
        out_dir = os.path.join(p["samples"], s)
        os.makedirs(out_dir, exist_ok=True)
        for name in os.listdir(out_dir):
            if name.endswith(".bin"):
                os.remove(os.path.join(out_dir, name))
        for vpu in VPUS:
            vals = arrays[s][vpu]
            if sys.byteorder != "little":
                raise SystemExit("big-endian host not supported")
            n = len(vals)
            nrows = rows_per_vpu[vpu]
            d = drops[s][vpu]
            ndrop = sum(d.values())
            if nrows == 0:
                raise SystemExit(f"{s} vpu {vpu}: no rows")
            if ndrop / nrows > MAX_DROP_FRACTION:
                raise SystemExit(f"{s} vpu {vpu}: dropped {ndrop}/{nrows} cells")
            if n < MIN_VALUES:
                raise SystemExit(f"{s} vpu {vpu}: only {n} values")
            st = stats_of(vals)
            if st["distinct_values"] < MIN_DISTINCT:
                raise SystemExit(f"{s} vpu {vpu}: only {st['distinct_values']} distinct values")
            if st["top_value_share"] >= MAX_TOP_SHARE:
                raise SystemExit(f"{s} vpu {vpu}: fill value {st['top_value']} holds {st['top_value_share']}")
            fname = f"vpu_{vpu}.bin"
            with open(os.path.join(out_dir, fname), "wb") as fo:
                vals.tofile(fo)
            rel = os.path.join("samples", DATASET_ID, s, fname)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": s,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": 8 * n,
                "value_count": n,
                "vpuid": vpu,
                "source_column": SERIES[s],
                "source_rows": nrows,
                "dropped_empty": d["empty"],
                "dropped_nonfinite": d["nonfinite"],
                "dropped_negative": d["negative"],
            }
            row.update(st)
            index_rows.append(row)
            print(f"sample {s} vpu={vpu} values={n} dropped={ndrop} zero={st['zero_count']} "
                  f"distinct={st['distinct_values']} top_share={st['top_value_share']} "
                  f"f32={st['float32_exact_fraction']} max={st['max']}")
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "csv_rows": total_rows,
        "rows_without_vpuid": dropped_rows_no_vpu,
        "rows_per_vpu": dict(rows_per_vpu),
        "series": {
            s: {
                "sample_count": sum(1 for r in index_rows if r["series_id"] == s),
                "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows if r["series_id"] == s),
                "value_count": sum(r["value_count"] for r in index_rows if r["series_id"] == s),
                "dropped": {k: sum(r[f"dropped_{k}"] for r in index_rows if r["series_id"] == s)
                            for k in ("empty", "nonfinite", "negative")},
            }
            for s in SERIES
        },
    }
    with open(os.path.join(p["filtered"], "build_summary.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print("build_summary " + json.dumps(summary, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-header")
    a.add_argument("--path", required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    {"check-header": cmd_check_header, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
