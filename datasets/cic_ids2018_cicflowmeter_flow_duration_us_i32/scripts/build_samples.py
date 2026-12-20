#!/usr/bin/env python3
"""Build CSE-CIC-IDS2018 'Flow Duration' int32 samples, one per capture day.

Streams each local CSV line by line (never loads a whole file), locates the
'Flow Duration' column by header name, skips rows that repeat the header
(counted), and packs every data row's value as a little-endian int32 in file
order. No sorting, de-duplication, label filtering or splitting.

Fatal (build fails): a row without exactly 80 comma-separated fields, a quote
character, an empty / non-integer token (decimal point, exponent, sign other
than a leading '-', 'NaN', 'Infinity'). A syntactically valid integer outside
int32 (upstream clock-skew artifacts such as -919011000000 us) drops that row;
dropped rows are counted and listed (line, value) in build_stats.json, and more
than MAX_DROP_FRAC of a day's rows dropped is fatal. In-range negative and zero
durations are kept with their native signed values and counted.

Usage: build_samples.py <DATA_ROOT> <RECIPE_DIR>
"""
import hashlib
import json
import os
import re
import sys
from array import array

DATASET_ID = "cic_ids2018_cicflowmeter_flow_duration_us_i32"
SERIES_ID = "flow_duration_us_i32"
FIELD = "Flow Duration"
N_FIELDS = 80
INT_RE = re.compile(rb"-?[0-9]+")
I32_MIN, I32_MAX = -(2 ** 31), 2 ** 31 - 1
FLUSH = 1 << 20
MAX_DROP_FRAC = 1e-4


def read_days(recipe_dir):
    days = []
    with open(os.path.join(recipe_dir, "scripts", "days.tsv"), encoding="ascii") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            label, name, size, etag = line.split("\t")
            days.append((label, name, int(size), etag))
    return days


def build_day(src, out_path):
    stats = {"rows": 0, "header_repeats": 0, "negative": 0, "zero": 0,
             "above_65535": 0, "min": None, "max": None,
             "dropped_out_of_int32": 0, "dropped_rows": []}
    distinct = set()
    buf = array("i")
    swap = sys.byteorder != "little"
    sha = hashlib.sha256()
    vmin, vmax = I32_MAX, I32_MIN
    with open(src, "rb") as fh, open(out_path + ".tmp", "wb") as out:
        header = fh.readline().rstrip(b"\r\n")
        cols = header.split(b",")
        if len(cols) != N_FIELDS:
            raise SystemExit("%s: header has %d fields" % (src, len(cols)))
        names = [c.decode("ascii") for c in cols]
        if names.count(FIELD) != 1:
            raise SystemExit("%s: '%s' not found exactly once in header" % (src, FIELD))
        idx = names.index(FIELD)
        lineno = 1
        for raw in fh:
            lineno += 1
            line = raw.rstrip(b"\r\n")
            if line == header:
                stats["header_repeats"] += 1
                continue
            if line.count(b",") != N_FIELDS - 1 or b'"' in line:
                raise SystemExit("%s:%d: malformed row %r" % (src, lineno, line[:200]))
            tok = line.split(b",", idx + 1)[idx]
            if not INT_RE.fullmatch(tok):
                raise SystemExit("%s:%d: non-integer %s %r" % (src, lineno, FIELD, tok))
            v = int(tok)
            if not (I32_MIN <= v <= I32_MAX):
                stats["dropped_out_of_int32"] += 1
                stats["dropped_rows"].append([lineno, v])
                print("%s:%d: dropped row, %s %d outside int32" % (os.path.basename(src), lineno, FIELD, v), flush=True)
                continue
            if v < 0:
                stats["negative"] += 1
            elif v == 0:
                stats["zero"] += 1
            elif v > 65535:
                stats["above_65535"] += 1
            if v < vmin:
                vmin = v
            if v > vmax:
                vmax = v
            distinct.add(v)
            buf.append(v)
            if len(buf) >= FLUSH:
                if swap:
                    buf.byteswap()
                b = buf.tobytes()
                out.write(b)
                sha.update(b)
                stats["rows"] += len(buf)
                buf = array("i")
        if buf:
            if swap:
                buf.byteswap()
            b = buf.tobytes()
            out.write(b)
            sha.update(b)
            stats["rows"] += len(buf)
    os.replace(out_path + ".tmp", out_path)
    if stats["dropped_out_of_int32"] > MAX_DROP_FRAC * (stats["rows"] + stats["dropped_out_of_int32"]):
        raise SystemExit("%s: too many out-of-int32 rows (%d)" % (src, stats["dropped_out_of_int32"]))
    stats["min"], stats["max"] = vmin, vmax
    stats["distinct"] = len(distinct)
    stats["sha256"] = sha.hexdigest()
    return stats


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sample_dir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(sample_dir, f))

    rows, all_stats = [], {}
    for label, name, size, _etag in read_days(recipe_dir):
        src = os.path.join(dl, name)
        if not os.path.isfile(src) or os.path.getsize(src) != size:
            raise SystemExit("missing or wrong-size local file %s (run download.sh)" % src)
        out = os.path.join(sample_dir, label + ".bin")
        st = build_day(src, out)
        if st["rows"] < 1000 or st["distinct"] < 2:
            raise SystemExit("%s: degenerate day (rows=%d distinct=%d)" % (label, st["rows"], st["distinct"]))
        st["source_file"] = name
        all_stats[label] = st
        nbytes = os.path.getsize(out)
        assert nbytes == 4 * st["rows"]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, data_root),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": nbytes,
            "value_count": st["rows"],
            "capture_day": label,
            "source_file": name,
            "source_field": FIELD,
            "min": st["min"],
            "max": st["max"],
            "sha256": st["sha256"],
        })
        print("built %s rows=%d header_repeats=%d dropped_out_of_int32=%d negative=%d zero=%d above_65535=%d min=%d max=%d distinct=%d"
              % (label, st["rows"], st["header_repeats"], st["dropped_out_of_int32"], st["negative"], st["zero"],
                 st["above_65535"], st["min"], st["max"], st["distinct"]), flush=True)

    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    total = sum(r["sample_size_bytes"] for r in rows)
    print("samples=%d values=%d bytes=%d header_repeats=%d dropped_out_of_int32=%d negative=%d zero=%d"
          % (len(rows), total // 4, total, sum(s["header_repeats"] for s in all_stats.values()),
             sum(s["dropped_out_of_int32"] for s in all_stats.values()),
             sum(s["negative"] for s in all_stats.values()), sum(s["zero"] for s in all_stats.values())))


if __name__ == "__main__":
    main()
