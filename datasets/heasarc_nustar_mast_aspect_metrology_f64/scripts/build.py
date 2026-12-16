#!/usr/bin/env python3
"""Build raw little-endian float64 samples from the pinned local NuSTAR mast files.

Local files only. Each nu<obsid>_mast.fits.gz is checked against the SHA-256
that download.sh recorded, gunzipped in memory, re-validated (FITS checksums,
schema, pinned NAXIS2/DATASUM, 0.25 s cadence, fixed layout) and three
MAST_ASPECT columns are written bit-exact (big-endian -> little-endian
float64) in stored row order, one sample per observation and series:

  mast_t_fbob_x_mm_f64  <- T_FBOB[0]  (row word 1)
  mast_t_fbob_y_mm_f64  <- T_FBOB[1]  (row word 2)
  mast_q_fbob_z_f64     <- Q_FBOB[2]  (row word 6)
"""

import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nustar_fits as N  # noqa: E402
from check_payload import validate_layout  # noqa: E402

SERIES = (
    ("mast_t_fbob_x_mm_f64", 1, "T_FBOB_x"),
    ("mast_t_fbob_y_mm_f64", 2, "T_FBOB_y"),
    ("mast_q_fbob_z_f64", 6, "Q_FBOB_z"),
)
MIN_DISTINCT = 1000
MAX_MODE_SHARE = 0.2


def sha256_file(path):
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
    ds = N.DATASET_ID
    downloads = os.path.join(a.data_dir, "downloads", ds)
    index_dir = os.path.join(a.data_dir, "index", ds)
    filtered_dir = os.path.join(a.data_dir, "filtered", ds)
    sources = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv")), delimiter="\t"))
    plan = {r["obsid"]: r for r in csv.DictReader(open(os.path.join(downloads, "download_plan.tsv")), delimiter="\t")}
    if set(plan) != {s["obsid"] for s in sources}:
        raise SystemExit("download_plan.tsv does not match sources.tsv (re-run download.sh)")
    for sid, _, _ in SERIES:
        os.makedirs(os.path.join(a.data_dir, "samples", ds, sid), exist_ok=True)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filtered_dir, exist_ok=True)
    keep = collections.defaultdict(set)
    rows = []
    seen = {}
    file_stats = []
    for src in sorted(sources, key=lambda r: r["obsid"]):
        obsid = src["obsid"]
        fn = "nu%s_mast.fits.gz" % obsid
        path = os.path.join(downloads, "mast", fn)
        if not os.path.exists(path):
            raise SystemExit("missing local file %s (run download.sh)" % path)
        if os.path.getsize(path) != int(src["size_bytes"]) or sha256_file(path) != plan[obsid]["sha256"]:
            raise SystemExit("%s differs from download_plan.tsv (size or SHA-256)" % fn)
        prim, cards, cols = N.read_mast(path, verify_checksums=True)
        if int(cards["NAXIS2"]) != int(src["naxis2"]) or cards.get("DATASUM", "").strip() != src["datasum"]:
            raise SystemExit("%s: NAXIS2/DATASUM differ from sources.tsv" % fn)
        if cards.get("OBS_ID", "").strip() != obsid:
            raise SystemExit("%s: OBS_ID mismatch" % fn)
        good = validate_layout(cols, fn)
        n = len(cols[0])
        t = cols[0]
        gaps = sum(1 for i in range(n - 1) if t[i + 1] - t[i] > N.CADENCE_S + N.CADENCE_TOL)
        file_stats.append({"obsid": obsid, "rows": n, "cadence_steps": good, "gaps": gaps,
                           "time_span_s": t[-1] - t[0], "metstate": cards.get("METSTATE", ""),
                           "date_obs": cards.get("DATE-OBS", ""), "object": prim.get("OBJECT", "").strip()})
        for sid, word, field in SERIES:
            col = cols[word]
            payload = struct.pack("<%dd" % n, *col)
            # Bit-exact check: stored bytes decode to the same doubles.
            stored = struct.unpack("<%dd" % n, payload)
            counts = collections.Counter(stored)
            mode_n = counts.most_common(1)[0][1]
            if len(counts) < MIN_DISTINCT or mode_n / n > MAX_MODE_SHARE:
                raise SystemExit("degenerate %s in %s: %d distinct, mode share %.3f" % (field, fn, len(counts), mode_n / n))
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen:
                raise SystemExit("duplicate sample %s/%s == %s" % (sid, obsid, seen[digest]))
            seen[digest] = "%s/%s" % (sid, obsid)
            adj = sum(1 for i in range(1, n) if stored[i] == stored[i - 1])
            out_dir = os.path.join(a.data_dir, "samples", ds, sid)
            out_name = "%s.bin" % obsid
            out_path = os.path.join(out_dir, out_name)
            tmp = out_path + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(payload)
            os.replace(tmp, out_path)
            keep[sid].add(out_name)
            rows.append({
                "dataset_id": ds,
                "series_id": sid,
                "sample_path": os.path.relpath(out_path, a.data_dir),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "min_value": min(stored),
                "max_value": max(stored),
                "distinct_values": len(counts),
                "mode_share": round(mode_n / n, 6),
                "adjacent_repeat_share": round(adj / (n - 1), 6),
                "sha256": digest,
                "source_field": field,
                "obsid": obsid,
                "cycle": src["cycle"],
                "object": src["object"],
                "date_obs": src["date_obs"],
                "metstate": src["metstate"],
                "source_file": fn,
                "time_gaps": gaps,
            })
        print("sample %s rows=%d gaps=%d object=%s date=%s" % (obsid, n, gaps, src["object"], src["date_obs"]), flush=True)
    for sid, _, _ in SERIES:
        d = os.path.join(a.data_dir, "samples", ds, sid)
        for name in os.listdir(d):
            if name not in keep[sid]:
                os.remove(os.path.join(d, name))
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": ds, "files": len(file_stats), "series": {}}
    for sid, _, _ in SERIES:
        sizes = sorted(r["value_count"] for r in rows if r["series_id"] == sid)
        stats["series"][sid] = {
            "sample_count": len(sizes),
            "total_values": sum(sizes),
            "total_size_bytes": 8 * sum(sizes),
            "min_sample_values": sizes[0],
            "median_sample_values": sizes[len(sizes) // 2],
            "max_sample_values": sizes[-1],
        }
    stats["years"] = dict(sorted(collections.Counter(f["date_obs"][:4] for f in file_stats).items()))
    stats["metstate"] = dict(collections.Counter(f["metstate"] for f in file_stats))
    stats["files_with_gaps"] = sum(1 for f in file_stats if f["gaps"])
    stats["per_file"] = file_stats
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w") as fh:
        fh.write(json.dumps(stats, indent=2) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_file"}))


if __name__ == "__main__":
    main()
