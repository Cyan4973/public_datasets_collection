#!/usr/bin/env python3
"""Build raw uint8 PHA-1 samples from the pinned local ROSAT PSPC-B bas files.

Local files only. Each <seq>_bas.fits.Z is checked against the SHA-256 that
download.sh recorded, decompressed with the gzip CLI (stdin -> memory; the
download is never modified), fully re-validated (check_payload.validate_fits)
and its STDEVT PHA column written as PHA-1 (0..255) in stored row order.
"""

import argparse
import collections
import csv
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rosat_fits as R  # noqa: E402
from check_payload import gunzip_z, validate_fits  # noqa: E402

SERIES_ID = "rosat_pspcb_stdevt_pha_u8"
MIN_DISTINCT = 20
MAX_MODE_SHARE = 0.5


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    ds = R.DATASET_ID
    downloads = os.path.join(a.data_dir, "downloads", ds)
    sample_dir = os.path.join(a.data_dir, "samples", ds, SERIES_ID)
    index_dir = os.path.join(a.data_dir, "index", ds)
    filtered_dir = os.path.join(a.data_dir, "filtered", ds)
    sources = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv")), delimiter="\t"))
    plan = {r["filename"]: r for r in csv.DictReader(open(os.path.join(downloads, "download_plan.tsv")), delimiter="\t")}
    if len(plan) != len(sources):
        raise SystemExit("download_plan.tsv has %d rows, sources.tsv %d" % (len(plan), len(sources)))
    os.makedirs(sample_dir, exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)
    keep = set()
    rows = []
    hist = [0] * 256
    seen = {}
    for src in sorted(sources, key=lambda r: r["seq"]):
        fn = src["filename"]
        path = os.path.join(downloads, "bas", fn)
        if not os.path.exists(path):
            raise SystemExit("missing local file %s (run download.sh)" % path)
        if sha256(path) != plan[fn]["sha256"]:
            raise SystemExit("SHA-256 of %s differs from download_plan.tsv" % fn)
        buf = gunzip_z(path)
        prim, ev, info, pha, dec = validate_fits(
            buf, fn, src["nevents"], src["stdevt_checksum"], src["stdevt_datasum"], src["date_obs"])
        counts = collections.Counter(pha)
        mode_val, mode_n = counts.most_common(1)[0]
        if len(counts) < MIN_DISTINCT or mode_n / len(pha) > MAX_MODE_SHARE:
            raise SystemExit("degenerate PHA stream in %s: %d distinct, mode share %.3f" % (fn, len(counts), mode_n / len(pha)))
        digest = hashlib.sha256(pha).hexdigest()
        if digest in seen:
            raise SystemExit("duplicate PHA stream %s == %s" % (fn, seen[digest]))
        seen[digest] = fn
        for v, n in counts.items():
            hist[v] += n
        out_name = "%s.bin" % src["seq"]
        out_path = os.path.join(sample_dir, out_name)
        tmp = out_path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(pha)
        os.replace(tmp, out_path)
        keep.add(out_name)
        rows.append({
            "dataset_id": ds,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out_path, a.data_dir),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(pha),
            "value_count": len(pha),
            "min_value": min(counts),
            "max_value": max(counts),
            "distinct_values": len(counts),
            "mode_share": round(mode_n / len(pha), 6),
            "sha256": digest,
            "sequence": src["seq"],
            "ror_num": int(src["ror"]),
            "source_file": fn,
            "date_obs": src["date_obs"],
            "object": src["object"],
            "time_decreases": dec,
        })
        print("sample %s events=%d min=%d max=%d distinct=%d time_decreases=%d" % (
            src["seq"], len(pha), min(counts), max(counts), len(counts), dec), flush=True)
    for name in os.listdir(sample_dir):
        if name not in keep:
            os.remove(os.path.join(sample_dir, name))
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": ds,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(sizes),
        "min_sample_values": sizes[0],
        "median_sample_values": sizes[len(sizes) // 2],
        "max_sample_values": sizes[-1],
        "date_range": [min(r["date_obs"] for r in rows), max(r["date_obs"] for r in rows)],
        "years": dict(sorted(collections.Counter(r["date_obs"][:4] for r in rows).items())),
        "files_with_time_decreases": sum(1 for r in rows if r["time_decreases"]),
        "aggregate_distinct_values": sum(1 for n in hist if n),
        "pha_minus_1_histogram": hist,
    }
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w") as fh:
        fh.write(json.dumps(stats, indent=2) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "pha_minus_1_histogram"}))


if __name__ == "__main__":
    main()
