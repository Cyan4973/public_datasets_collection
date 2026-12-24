#!/usr/bin/env python3
"""Independent verification of chembl37_target_ic50_standard_value_nm_f64.

Re-derives every sample from the local REST pages (same missing-value policy as
build.py: drop rows whose data_validity_comment is 'Outside typical range' or
'Potential transcription error'; any other non-null comment, null value, or
non-positive/non-finite unflagged value is fatal), compares bytes, checks the
index rows and the manifest totals, and rejects degenerate samples.
"""
import argparse
import collections
import glob
import hashlib
import json
import math
import os
import statistics
import struct
import tomllib

DATASET_ID = "chembl37_target_ic50_standard_value_nm_f64"
DROP = ("Outside typical range", "Potential transcription error")
KEEP = (None, "Manually validated")
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count")


def die(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root

    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    if man["dataset_id"] != DATASET_ID:
        die("manifest dataset_id")
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        die("expected exactly one primary series")
    ser = series[0]
    for k in ("role", "representation_class", "natural_record_kind", "source_format", "source_field"):
        if not ser.get(k):
            die(f"series missing {k}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("float", 64, "little"):
        die("series type declaration")
    sid = ser["id"]

    targets = []
    with open(os.path.join(a.recipe_dir, "scripts", "targets.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if line.strip() and not line.startswith("#"):
                f = line.rstrip("\n").split("\t")
                targets.append((f[0], int(f[1])))

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_target = {}
    for r in index:
        for k in REQUIRED_INDEX:
            if k not in r:
                die(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (
                DATASET_ID, sid, "float", 64, "little", 8, "ieee754"):
            die(f"index row type fields wrong: {r['sample_path']}")
        by_target[r["target_chembl_id"]] = r
    if sorted(by_target) != sorted(t for t, _ in targets) or len(index) != len(targets):
        die("index rows do not match the pinned target list one-to-one")

    sample_dir = os.path.join(root, "samples", DATASET_ID, sid)
    on_disk = sorted(os.path.basename(p) for p in glob.glob(os.path.join(sample_dir, "*")))
    if on_disk != sorted(f"{t}.bin" for t, _ in targets):
        die("sample directory contents differ from pinned targets")

    counts = []
    total_bytes = 0
    all_vals_distinct = set()
    page_dir = os.path.join(root, "downloads", DATASET_ID, "pages")
    for tid, total in targets:
        files = sorted(glob.glob(os.path.join(page_dir, tid, "*.json")))
        if len(files) != -(-total // 1000):
            die(f"{tid}: {len(files)} page files for total {total}")
        expect = []
        ids = []
        last = None
        nsrc = 0
        for fp in files:
            with open(fp, encoding="utf-8") as fh:
                page = json.load(fh)
            for rec in page["activities"]:
                nsrc += 1
                if last is not None and rec["activity_id"] <= last:
                    die(f"{tid}: activity order")
                last = rec["activity_id"]
                c = rec["data_validity_comment"]
                if c in DROP:
                    continue
                if c not in KEEP:
                    die(f"{tid}: unexpected comment {c!r}")
                x = float(rec["standard_value"])
                if not (math.isfinite(x) and x > 0):
                    die(f"{tid}: bad unflagged value {rec['standard_value']!r}")
                expect.append(x)
                ids.append(last)
        if nsrc != total:
            die(f"{tid}: {nsrc} source rows != {total}")
        blob = b"".join(struct.pack("<d", x) for x in expect)
        path = os.path.join(sample_dir, f"{tid}.bin")
        with open(path, "rb") as fh:
            got = fh.read()
        if got != blob:
            die(f"{tid}: sample bytes differ from re-derivation")
        r = by_target[tid]
        if r["sample_path"] != os.path.relpath(path, root):
            die(f"{tid}: sample_path {r['sample_path']}")
        if r["value_count"] != len(expect) or r["sample_size_bytes"] != len(got):
            die(f"{tid}: index counts")
        if r["sha256"] != hashlib.sha256(got).hexdigest():
            die(f"{tid}: index sha256")
        if r["min"] != min(expect) or r["max"] != max(expect):
            die(f"{tid}: index min/max")
        if r["first_activity_id"] != ids[0] or r["last_activity_id"] != ids[-1]:
            die(f"{tid}: index activity id range")
        distinct = set(expect)
        if len(expect) < 1000 or len(distinct) < 50 or min(expect) == max(expect):
            die(f"{tid}: degenerate sample n={len(expect)} distinct={len(distinct)}")
        top, top_n = collections.Counter(expect).most_common(1)[0]
        if top_n / len(expect) >= 0.5:
            die(f"{tid}: one value {top} fills >= 50% of the sample")
        with open(os.path.join(root, "filtered", DATASET_ID, "activity_ids", f"{tid}.txt"),
                  encoding="ascii") as fh:
            if [int(l) for l in fh if l.strip()] != ids:
                die(f"{tid}: activity_id sidecar mismatch")
        counts.append(len(expect))
        total_bytes += len(got)
        all_vals_distinct |= distinct

    if ser["sample_count"] != len(counts) or ser["total_size_bytes"] != total_bytes:
        die(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized "
            f"{len(counts)}/{total_bytes}")
    if sum(counts) < 10000 or statistics.median(counts) < 1000:
        die("acceptance floor")
    print(f"verify ok: samples={len(counts)} values={sum(counts)} bytes={total_bytes} "
          f"median_values={statistics.median(counts)} min_values={min(counts)} "
          f"global_distinct={len(all_vals_distinct)}")


if __name__ == "__main__":
    main()
