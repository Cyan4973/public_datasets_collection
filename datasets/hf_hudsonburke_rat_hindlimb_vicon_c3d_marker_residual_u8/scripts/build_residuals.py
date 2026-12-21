#!/usr/bin/env python3
"""Build marker-residual u8 samples from the downloaded C3D trials.

Usage: build_residuals.py <data_root> <sources.tsv>

For every row of sources.tsv (sorted order), parse the local C3D with
scripts/c3d.py, emit the residual byte of every point slot of every frame
(frame-major, slot order as stored) as one raw uint8 sample, unless the trial
is dropped by one of the two pinned rules:
  zero_residual_reexport : every valid (w >= 0) residual is 0
  mostly_invalid         : invalid share (w < 0 -> 255) >= 0.80
"""
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c3d  # noqa: E402

DATASET_ID = "hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8"
SERIES_ID = "marker_residual_u8"
MAX_INVALID_SHARE = 0.80


def sample_name(path):
    rel = path[len("sourcedata/"):] if path.startswith("sourcedata/") else path
    rel = rel[:-4] if rel.endswith(".c3d") else rel
    return re.sub(r"[^A-Za-z0-9._-]", "_", rel.replace("/", "__")) + ".bin"


def read_sources(path):
    rows = []
    with open(path) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    return rows


def local_path(data_root, src_path):
    return os.path.join(data_root, "downloads", DATASET_ID, src_path)


def main():
    data_root, sources = sys.argv[1], sys.argv[2]
    rows = read_sources(sources)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin") or fn.endswith(".tmp"):
            os.remove(os.path.join(out_dir, fn))

    index = []
    dropped = []
    names = set()
    hist = [0] * 256
    for r in rows:
        p = r["path"]
        lp = local_path(data_root, p)
        with open(lp, "rb") as fh:
            buf = fh.read()
        if len(buf) != int(r["size_bytes"]):
            raise SystemExit(f"FATAL size mismatch {p}")
        h = c3d.parse_header_and_params(buf)
        lay = c3d.layout(h, len(buf))
        if not lay["labels"] or not all(c3d.UNLABELLED_RE.match(x) for x in lay["labels"]):
            raise SystemExit(f"FATAL labelled trial in sources: {p}")
        res, n_inv, valid_max, n_valid_255 = c3d.residual_bytes(buf, lay)
        n = len(res)
        if valid_max <= 0:
            dropped.append({"path": p, "reason": "zero_residual_reexport",
                            "value_count": n, "invalid_count": n_inv})
            continue
        if n_inv >= MAX_INVALID_SHARE * n:
            dropped.append({"path": p, "reason": "mostly_invalid",
                            "value_count": n, "invalid_count": n_inv})
            continue
        name = sample_name(p)
        if name in names:
            raise SystemExit(f"FATAL duplicate sample name {name}")
        names.add(name)
        op = os.path.join(out_dir, name)
        with open(op + ".tmp", "wb") as fh:
            fh.write(res)
        os.replace(op + ".tmp", op)
        cnt = [0] * 256
        for b in res:
            cnt[b] += 1
        for i in range(256):
            hist[i] += cnt[i]
        distinct = sum(1 for c in cnt if c)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(op, data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "sample_shape": [lay["nframes"], lay["used"]],
            "source_path": p,
            "source_sha256": r["sha256"],
            "frames": lay["nframes"],
            "point_slots": lay["used"],
            "invalid_count": n_inv,
            "valid_255_count": n_valid_255,
            "invalid_share": round(n_inv / n, 6),
            "distinct_values": distinct,
            "min": min(res),
            "max": max(res),
            "sha256": hashlib.sha256(res).hexdigest(),
        })
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for e in index:
            fh.write(json.dumps(e, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"),
               os.path.join(idx_dir, "samples.jsonl"))
    total = sum(e["value_count"] for e in index)
    vals = sorted(e["value_count"] for e in index)
    med = vals[len(vals) // 2] if vals else 0
    report = {
        "dataset_id": DATASET_ID,
        "sources": len(rows),
        "samples": len(index),
        "dropped": dropped,
        "dropped_counts": {k: sum(1 for d in dropped if d["reason"] == k)
                           for k in ("zero_residual_reexport", "mostly_invalid")},
        "total_values": total,
        "median_values": med,
        "invalid_share_overall": round(hist[255] / total, 6) if total else None,
        "distinct_values_overall": sum(1 for c in hist if c),
        "histogram": hist,
    }
    with open(os.path.join(flt_dir, "build_report.json"), "w") as fh:
        json.dump(report, fh, indent=1)
    print(f"samples={len(index)} dropped={len(dropped)} "
          f"{report['dropped_counts']} total_values={total} median={med} "
          f"invalid_share={report['invalid_share_overall']} "
          f"distinct={report['distinct_values_overall']}")
    if len(index) < 20:
        raise SystemExit("FATAL fewer than 20 samples")


if __name__ == "__main__":
    main()
