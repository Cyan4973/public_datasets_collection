#!/usr/bin/env python3
"""Independently re-derive and check the CSE-CIC-IDS2018 Flow Duration samples.

Re-parses every local CSV with the stdlib csv module (a different code path
from build_samples.py), applies the same policy (skip and count rows equal to
the header; every other row must have 80 fields and an exact integer
'Flow Duration'; rows whose integer is outside int32 are dropped and listed;
in-range negatives/zeros kept and counted), re-packs the
values with struct, and compares byte-for-byte (SHA-256) with each sample.
Also checks index fields, stored min/max, build_stats agreement, sample
non-degeneracy, use of the upper bytes, no duplicate samples, and the manifest
sample_count / total_size_bytes.

Usage: verify_samples.py <DATA_ROOT> <RECIPE_DIR>
"""
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "cic_ids2018_cicflowmeter_flow_duration_us_i32"
SERIES_ID = "flow_duration_us_i32"
FIELD = "Flow Duration"


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def exact_int(tok):
    body = tok[1:] if tok.startswith("-") else tok
    if not body or not body.isascii() or not body.isdigit():
        return None
    return int(tok)


def rederive(path):
    sha = hashlib.sha256()
    n = hdr = neg = zero = big = 0
    vmin = vmax = None
    distinct = set()
    dropped = []
    pack = struct.Struct("<%di" % 65536)
    pending = []
    with open(path, "r", encoding="latin-1", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        idx = header.index(FIELD)
        if header.count(FIELD) != 1:
            fail("%s: ambiguous header" % path)
        for row in reader:
            if row == header:
                hdr += 1
                continue
            if len(row) != len(header):
                fail("%s:%d: %d fields" % (path, reader.line_num, len(row)))
            v = exact_int(row[idx])
            if v is None:
                fail("%s:%d: bad %s %r" % (path, reader.line_num, FIELD, row[idx]))
            if v < -2147483648 or v > 2147483647:
                dropped.append([reader.line_num, v])
                continue
            if v < 0:
                neg += 1
            elif v == 0:
                zero += 1
            elif v > 65535:
                big += 1
            vmin = v if vmin is None or v < vmin else vmin
            vmax = v if vmax is None or v > vmax else vmax
            distinct.add(v)
            pending.append(v)
            if len(pending) == 65536:
                sha.update(pack.pack(*pending))
                n += len(pending)
                pending = []
    if pending:
        sha.update(struct.pack("<%di" % len(pending), *pending))
        n += len(pending)
    return {"rows": n, "header_repeats": hdr, "negative": neg, "zero": zero,
            "above_65535": big, "min": vmin, "max": vmax, "distinct": len(distinct),
            "sha256": sha.hexdigest(), "dropped_out_of_int32": len(dropped),
            "dropped_rows": dropped}


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    days = []
    with open(os.path.join(recipe_dir, "scripts", "days.tsv"), encoding="ascii") as fh:
        for line in fh:
            if line.strip() and not line.startswith("#"):
                label, name, size, _ = line.rstrip("\n").split("\t")
                days.append((label, name, int(size)))
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path) as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    with open(os.path.join(data_root, "filtered", DATASET_ID, "build_stats.json")) as fh:
        build_stats = json.load(fh)
    if len(index) != len(days):
        fail("index has %d rows, expected %d" % (len(index), len(days)))

    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if on_disk != sorted(label + ".bin" for label, _, _ in days):
        fail("unexpected files in %s: %s" % (sample_dir, on_disk))

    total_bytes = total_vals = total_big = 0
    shas = set()
    for (label, name, size), row in zip(days, index):
        src = os.path.join(data_root, "downloads", DATASET_ID, name)
        if os.path.getsize(src) != size:
            fail("%s: wrong source size" % src)
        sample = os.path.join(sample_dir, label + ".bin")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID,
                  "sample_path": os.path.relpath(sample, data_root), "numeric_kind": "int",
                  "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                  "capture_day": label, "source_file": name, "source_field": FIELD}
        for k, v in expect.items():
            if row.get(k) != v:
                fail("%s: index field %s=%r, expected %r" % (label, k, row.get(k), v))
        nbytes = os.path.getsize(sample)
        if row["sample_size_bytes"] != nbytes or row["value_count"] * 4 != nbytes:
            fail("%s: index size fields disagree with file (%d bytes)" % (label, nbytes))
        r = rederive(src)
        got_sha = file_sha(sample)
        if r["sha256"] != got_sha or row["sha256"] != got_sha:
            fail("%s: re-derived bytes differ from sample" % label)
        if r["rows"] != row["value_count"]:
            fail("%s: value_count mismatch" % label)
        # stored min/max from the stored int32 bytes
        if (row["min"], row["max"]) != (r["min"], r["max"]):
            fail("%s: index min/max %s/%s != %s/%s" % (label, row["min"], row["max"], r["min"], r["max"]))
        bs = build_stats.get(label, {})
        if r["dropped_out_of_int32"] > 1e-4 * (r["rows"] + r["dropped_out_of_int32"]):
            fail("%s: too many out-of-int32 rows (%d)" % (label, r["dropped_out_of_int32"]))
        for k in ("rows", "header_repeats", "dropped_out_of_int32", "dropped_rows", "negative", "zero", "above_65535", "distinct", "min", "max"):
            if bs.get(k) != r[k]:
                fail("%s: build_stats %s=%r but verify counted %r" % (label, k, bs.get(k), r[k]))
        if r["rows"] < 1000:
            fail("%s: fewer than 1000 values" % label)
        if r["distinct"] < 100 or r["min"] == r["max"]:
            fail("%s: degenerate sample (distinct=%d)" % (label, r["distinct"]))
        if got_sha in shas:
            fail("%s: duplicate sample" % label)
        shas.add(got_sha)
        total_bytes += nbytes
        total_vals += r["rows"]
        total_big += r["above_65535"]
        print("ok %s values=%d header_repeats=%d dropped_out_of_int32=%d negative=%d zero=%d above_65535=%d min=%d max=%d distinct=%d"
              % (label, r["rows"], r["header_repeats"], r["dropped_out_of_int32"], r["negative"], r["zero"], r["above_65535"],
                 r["min"], r["max"], r["distinct"]), flush=True)

    if total_big < 0.01 * total_vals:
        fail("fewer than 1%% of values use the upper bytes (%d of %d)" % (total_big, total_vals))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare series %s once" % SERIES_ID)
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d"
             % (s["sample_count"], s["total_size_bytes"], len(index), total_bytes))
    print("verify ok samples=%d values=%d bytes=%d above_65535=%.4f"
          % (len(index), total_vals, total_bytes, total_big / total_vals))


if __name__ == "__main__":
    main()
