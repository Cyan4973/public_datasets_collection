#!/usr/bin/env python3
"""Build uint32 PAYLOAD samples (one per data year) from the downloaded
T-100 Segment (All Carriers) zips.

Per year: keep U.S.-carrier rows (DATA_SOURCE DU or IU), parse PAYLOAD
('<digits>.00') to an integer (rows whose PAYLOAD has nonzero hundredths, a
rare source anomaly bounded by validate_year.py, are dropped and counted), order rows by
(UNIQUE_CARRIER, ORIGIN, DEST, AIRCRAFT_TYPE, AIRCRAFT_CONFIG, CLASS,
 DATA_SOURCE, MONTH as int, PAYLOAD as int) and write the PAYLOAD values as a
little-endian uint32 array to samples/<id>/payload_lb_u32/<YEAR>.bin.
"""
import argparse
import array
import collections
import csv
import hashlib
import io
import json
import os
import re
import sys
import zipfile

DATASET_ID = "bts_t100_segment_monthly_payload_lb_u32"
SERIES_ID = "payload_lb_u32"
DATA_MEMBER = "T_T100_SEGMENT_ALL_CARRIER.csv"
COLUMNS = ["YEAR", "MONTH", "UNIQUE_CARRIER", "ORIGIN", "DEST", "AIRCRAFT_TYPE",
           "AIRCRAFT_CONFIG", "CLASS", "DATA_SOURCE", "PAYLOAD"]
PAYLOAD_RE = re.compile(r"^(\d+)\.(\d\d)$")
FIRST_YEAR, LAST_YEAR = 1990, 2025


def die(msg):
    print("build: FATAL " + msg, file=sys.stderr)
    sys.exit(1)


def load_year(zip_path, year):
    with zipfile.ZipFile(zip_path) as zf, zf.open(DATA_MEMBER) as raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
        header = next(reader)
        if sorted(header) != sorted(COLUMNS):
            die("%s: header %r" % (zip_path, header))
        ix = {c: header.index(c) for c in COLUMNS}
        recs = []
        total = 0
        dropped = collections.Counter()
        nonint = 0
        for row in reader:
            total += 1
            if len(row) != len(header):
                die("%s: row %d has %d fields" % (zip_path, total, len(row)))
            if row[ix["YEAR"]] != str(year):
                die("%s: row %d YEAR %r" % (zip_path, total, row[ix["YEAR"]]))
            ds = row[ix["DATA_SOURCE"]]
            if ds not in ("DU", "IU"):
                if ds not in ("DF", "IF"):
                    die("%s: row %d DATA_SOURCE %r" % (zip_path, total, ds))
                dropped[ds] += 1
                continue
            m = PAYLOAD_RE.match(row[ix["PAYLOAD"]])
            if not m:
                die("%s: row %d PAYLOAD %r" % (zip_path, total, row[ix["PAYLOAD"]]))
            if m.group(2) != "00":
                nonint += 1
                continue
            payload = int(m.group(1))
            if payload >= 1 << 32:
                die("%s: row %d PAYLOAD %d >= 2^32" % (zip_path, total, payload))
            month = int(row[ix["MONTH"]])
            if not 1 <= month <= 12:
                die("%s: row %d MONTH %d" % (zip_path, total, month))
            recs.append((row[ix["UNIQUE_CARRIER"]], row[ix["ORIGIN"]], row[ix["DEST"]],
                         row[ix["AIRCRAFT_TYPE"]], row[ix["AIRCRAFT_CONFIG"]], row[ix["CLASS"]],
                         ds, month, payload))
    if nonint > max(25, 1e-4 * total):
        die("%s: %d non-integer PAYLOAD rows exceed the anomaly cap" % (zip_path, nonint))
    recs.sort()
    return recs, total, dropped, nonint


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    flt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "years": {}}
    for year in range(FIRST_YEAR, LAST_YEAR + 1):
        zp = os.path.join(dl, "T100_SEGMENT_ALL_CARRIER_%d.zip" % year)
        if not os.path.isfile(zp):
            die("missing %s (run download.sh)" % zp)
        recs, total, dropped, nonint = load_year(zp, year)
        values = array.array("I", (r[8] for r in recs))
        if values.itemsize != 4:
            die("array('I') itemsize %d" % values.itemsize)
        if sys.byteorder != "little":
            values.byteswap()
        data = values.tobytes()
        rel = "samples/%s/%s/%d.bin" % (DATASET_ID, SERIES_ID, year)
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(data)
        vals = [r[8] for r in recs]
        n = len(vals)
        counts = collections.Counter(vals)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": n,
            "year": year,
            "source_rows": total,
            "foreign_carrier_rows_dropped": dict(sorted(dropped.items())),
            "non_integer_payload_rows_dropped": nonint,
            "min": min(vals),
            "max": max(vals),
            "zero_count": counts.get(0, 0),
            "above_65535_count": sum(1 for v in vals if v > 65535),
            "distinct_values": len(counts),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        index_rows.append(row)
        stats["years"][str(year)] = {k: row[k] for k in (
            "source_rows", "foreign_carrier_rows_dropped", "non_integer_payload_rows_dropped", "value_count", "zero_count",
            "above_65535_count", "distinct_values", "min", "max")}
        print("year=%d source_rows=%d nonint_dropped=%d kept=%d zeros=%d gt65535=%d distinct=%d max=%d"
              % (year, total, nonint, n, row["zero_count"], row["above_65535_count"],
                 row["distinct_values"], row["max"]))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(index_rows)
    stats["total_values"] = sum(r["value_count"] for r in index_rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("samples=%d total_values=%d total_size_bytes=%d"
          % (stats["sample_count"], stats["total_values"], stats["total_size_bytes"]))


if __name__ == "__main__":
    main()
