#!/usr/bin/env python3
"""Validate downloads and build samples for umbra_hetch_hetchy_gec_spotlight_amplitude_u8.

  recipe.py validate --sources S --download-dir D
  recipe.py build    --sources S --download-dir D --data-root R
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gec_tiff  # noqa: E402

DATASET_ID = "umbra_hetch_hetchy_gec_spotlight_amplitude_u8"
SERIES_ID = "gec_amplitude_u8"
MAX_ZERO_FRACTION = 0.35
MAX_TOP_SHARE = 0.35
MIN_DISTINCT = 128
MEAN_RANGE = (20.0, 100.0)


def load_sources(path):
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(header, line.rstrip("\n").split("\t"))) for line in f if line.strip()]
    for r in rows:
        for k in ("ordinal", "size", "part_size", "width", "height", "tiles"):
            r[k] = int(r[k])
    return rows


def multipart_etag(path, part_size):
    digests = []
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(part_size)
            if not b:
                break
            digests.append(hashlib.md5(b).digest())
            sha.update(b)
    if len(digests) == 1:
        return hashlib.md5(open(path, "rb").read()).hexdigest(), sha.hexdigest()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}", sha.hexdigest()


def histogram(data):
    return [data.count(bytes((v,))) for v in range(256)]


def stats_from_hist(hist):
    n = sum(hist)
    nz = n - hist[0]
    mean = sum(v * c for v, c in enumerate(hist)) / n
    mode = max(range(256), key=lambda v: hist[v])
    mode_nz = max(range(1, 256), key=lambda v: hist[v])
    h0 = -sum(c / n * math.log2(c / n) for c in hist if c)
    return {
        "value_min": min(v for v in range(256) if hist[v]),
        "value_max": max(v for v in range(256) if hist[v]),
        "distinct_values": sum(1 for c in hist if c),
        "zero_fraction": round(hist[0] / n, 6),
        "mode": mode,
        "top_value_share": round(hist[mode] / n, 6),
        "mode_nonzero": mode_nz,
        "mean": round(mean, 4),
        "mean_nonzero": round((mean * n) / nz, 4) if nz else 0.0,
        "saturated_255_fraction": round(hist[255] / n, 6),
        "entropy_bits": round(h0, 4),
    }


def check_stats(core, s):
    problems = []
    if s["distinct_values"] < MIN_DISTINCT:
        problems.append(f"distinct_values {s['distinct_values']} < {MIN_DISTINCT}")
    if s["zero_fraction"] > MAX_ZERO_FRACTION:
        problems.append(f"zero_fraction {s['zero_fraction']} > {MAX_ZERO_FRACTION}")
    if s["top_value_share"] > MAX_TOP_SHARE:
        problems.append(f"top_value_share {s['top_value_share']} > {MAX_TOP_SHARE}")
    if not MEAN_RANGE[0] <= s["mean"] <= MEAN_RANGE[1]:
        problems.append(f"mean {s['mean']} outside {MEAN_RANGE}")
    if problems:
        raise SystemExit(f"degenerate or off-regime sample {core}: " + "; ".join(problems))


def gec_path(download_dir, r):
    return os.path.join(download_dir, f"{r['core']}_GEC.tif")


def validate(a):
    rows = load_sources(a.sources)
    for r in rows:
        path = gec_path(a.download_dir, r)
        size = os.path.getsize(path)
        if size != r["size"]:
            raise SystemExit(f"size mismatch {path}: {size} != {r['size']}")
        etag, sha = multipart_etag(path, r["part_size"])
        if etag != r["etag"]:
            raise SystemExit(f"ETag mismatch {path}: {etag} != pinned {r['etag']}")
        with open(path, "rb") as f:
            try:
                tags = gec_tiff.read_ifd0(f)
                w, h, offs, _ = gec_tiff.assert_regime(tags, size)
            except gec_tiff.GecError as e:
                raise SystemExit(f"layout rejected {path}: {e}")
            if (w, h, len(offs)) != (r["width"], r["height"], r["tiles"]):
                raise SystemExit(f"dims mismatch {path}: {w}x{h}/{len(offs)} vs pinned")
            # Cheap content sanity: the central tile must be non-constant.
            mid = offs[len(offs) // 2]
            f.seek(mid)
            t = f.read(gec_tiff.TILE_BYTES)
            if len(set(t)) < 32:
                raise SystemExit(f"central tile of {path} nearly constant")
        print(f"valid ordinal={r['ordinal']} core={r['core']} bytes={size} etag={etag} sha256={sha} dims={w}x{h}")


def build(a):
    rows = load_sources(a.sources)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".u8") or fn.endswith(".tmp"):
            os.remove(os.path.join(out_dir, fn))
    index_rows, total_bytes = [], 0
    for r in rows:
        src = gec_path(a.download_dir, r)
        name = f"{r['ordinal']:02d}_{r['core']}.u8"
        dst = os.path.join(out_dir, name)
        with open(dst + ".tmp", "wb") as out:
            w, h = gec_tiff.decode_to(src, out)
        if (w, h) != (r["width"], r["height"]):
            raise SystemExit(f"dims mismatch {src}")
        with open(dst + ".tmp", "rb") as f:
            data = f.read()
        if len(data) != w * h:
            raise SystemExit(f"output length {len(data)} != {w}*{h}")
        s = stats_from_hist(histogram(data))
        check_stats(r["core"], s)
        os.replace(dst + ".tmp", dst)
        total_bytes += len(data)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(dst, a.data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "sample_shape": [h, w],
            "sample_axes": ["gec_row", "gec_col"],
            "sha256": hashlib.sha256(data).hexdigest(),
            "collect": r["core"],
            "collector": r["collector"],
            "source_key": r["key"],
            "source_etag": r["etag"],
            "source_bytes": r["size"],
            **s,
        }
        index_rows.append(row)
        print(f"sample {name} {h}x{w} bytes={len(data)} zero={s['zero_fraction']} mode={s['mode']} "
              f"mode_nz={s['mode_nonzero']} mean={s['mean']} H0={s['entropy_bits']} top={s['top_value_share']}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
               "total_size_bytes": total_bytes,
               "means": [x["mean"] for x in index_rows],
               "zero_fractions": [x["zero_fraction"] for x in index_rows]}
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print(f"built samples={len(index_rows)} total_bytes={total_bytes}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--sources", required=True)
    v.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    validate(a) if a.cmd == "validate" else build(a)


if __name__ == "__main__":
    main()
