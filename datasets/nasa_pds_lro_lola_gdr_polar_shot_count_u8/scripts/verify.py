#!/usr/bin/env python3
"""Independent verification for nasa_pds_lro_lola_gdr_polar_shot_count_u8.

Does not import ldec.py. Re-reads each PDS3 label with plain regexes,
re-hashes the source IMG and the emitted sample (must be byte-identical),
recomputes the uint8 histogram with collections.Counter, and checks every
index field, the label MINIMUM/MAXIMUM, the fill rule and manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_pds_lro_lola_gdr_polar_shot_count_u8"
SERIES_ID = "lola_ldec_polar_count_u8"
RECIPE = Path(__file__).resolve().parent.parent
CHUNK = 8 * 1024 * 1024


def fail(msg: str) -> None:
    sys.exit(f"verify FAILED: {msg}")


def label_field(text: str, key: str) -> str:
    vals = re.findall(rf"(?m)^\s*{key}\s*=\s*(.+?)\s*$", text)
    if len(vals) != 1:
        fail(f"label field {key}: expected exactly one occurrence, got {vals}")
    return vals[0].strip().strip('"')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--repo-root", default=str(RECIPE.parent.parent))
    a = ap.parse_args()
    data_dir = Path(a.data_dir)
    if not data_dir.is_absolute():
        data_dir = Path(a.repo_root) / data_dir
    dl = data_dir / "downloads" / DATASET_ID
    # tomllib-free (python3 < 3.11 compatible) read of the single series block
    mtext = (RECIPE / "manifest.toml").read_text(encoding="utf-8")
    blocks = mtext.split("[[series]]")
    if len(blocks) != 2 or f'id = "{SERIES_ID}"' not in blocks[1] or 'role = "primary"' not in blocks[1]:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    series = {k: int(re.search(rf"(?m)^{k}\s*=\s*(\d+)\s*$", blocks[1]).group(1))
              for k in ("sample_count", "total_size_bytes")}

    with (RECIPE / "sources.tsv").open(newline="", encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    pairs = [(r["pole"], r["map_scale_m"]) for r in sources]
    if len(set(pairs)) != len(pairs):
        fail(f"two products share pole and pixel size (crop duplicates): {pairs}")

    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if [r["sample_id"] for r in rows] != [s["product"] for s in sources]:
        fail("index order/products differ from sources.tsv")
    on_disk = sorted(p.name for p in (data_dir / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(f"{s['product']}.bin" for s in sources):
        fail(f"unexpected files in sample directory: {on_disk}")

    seen_sha = set()
    total = 0
    for src, row in zip(sources, rows):
        name = src["product"]
        text = (dl / f"{name}.lbl").read_text(encoding="ascii")
        need = {"SAMPLE_BITS": "8", "SAMPLE_TYPE": "LSB_INTEGER", "SCALING_FACTOR": "1",
                "OFFSET": "0", "NAME": "COUNT", "DATA_SET_ID": "LRO-L-LOLA-4-GDR-V1.0",
                "PRODUCT_VERSION_ID": "V2.1"}
        for k, v in need.items():
            got = label_field(text, k)
            if got != v:
                fail(f"{name}: label {k}={got!r}, expected {v!r}")
        dims = {k: int(label_field(text, k)) for k in ("LINES", "LINE_SAMPLES", "FILE_RECORDS", "RECORD_BYTES")}
        if len(set(dims.values())) != 1:
            fail(f"{name}: label dims not all equal {dims}")
        n = dims["LINES"] * dims["LINE_SAMPLES"]
        lmin = int(label_field(text, "MINIMUM"))
        lmax = int(label_field(text, "MAXIMUM"))
        scale = int(float(label_field(text, "MAP_SCALE").split("<")[0]))
        if scale != int(src["map_scale_m"]):
            fail(f"{name}: MAP_SCALE {scale} != sources.tsv")

        img = dl / f"{name}.img"
        sample = data_dir / row["sample_path"]
        if img.stat().st_size != n or sample.stat().st_size != n:
            fail(f"{name}: IMG/sample size != LINES*LINE_SAMPLES={n}")
        h_img_md5, h_img, h_smp = hashlib.md5(), hashlib.sha256(), hashlib.sha256()
        counts: Counter = Counter()
        prev_row = None
        identical_rows = 0
        with img.open("rb") as fi, sample.open("rb") as fs:
            while True:
                a_ = fi.read(CHUNK)
                b_ = fs.read(CHUNK)
                if a_ != b_:
                    fail(f"{name}: sample bytes differ from source IMG")
                if not a_:
                    break
                h_img_md5.update(a_)
                h_img.update(a_)
                h_smp.update(b_)
                counts.update(b_)
        if h_img_md5.hexdigest() != src["img_md5"]:
            fail(f"{name}: IMG md5 differs from PDS volume MD5 list")
        sha = h_smp.hexdigest()
        if sha != h_img.hexdigest() or sha != row["sha256"]:
            fail(f"{name}: sha256 mismatch (index/sample/IMG)")
        if sha in seen_sha:
            fail(f"{name}: duplicate raster")
        seen_sha.add(sha)

        vmin, vmax = min(counts), max(counts)
        if (vmin, vmax) != (lmin, lmax):
            fail(f"{name}: recomputed uint8 min/max {vmin}/{vmax} != label {lmin}/{lmax}")
        top_v, top_c = counts.most_common(1)[0]
        zero_frac = counts.get(0, 0) / n
        checks = {
            "min": vmin, "max": vmax, "distinct_values": len(counts), "mode_value": top_v,
            "value_count": n, "sample_size_bytes": n, "element_size_bytes": 1, "bit_width": 8,
            "numeric_kind": "uint", "endianness": "little", "dataset_id": DATASET_ID,
            "series_id": SERIES_ID, "shape": [dims["LINES"], dims["LINE_SAMPLES"]],
            "label_minimum": lmin, "label_maximum": lmax, "map_scale_m": scale,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r}, recomputed {v!r}")
        if abs(row["zero_fraction"] - zero_frac) > 1e-6:
            fail(f"{name}: zero_fraction {row['zero_fraction']} != {zero_frac}")
        if abs(row["mode_fraction"] - top_c / n) > 1e-6:
            fail(f"{name}: mode_fraction mismatch")
        if top_c / n >= 0.80:
            fail(f"{name}: value {top_v} fills {top_c / n:.3f} >= 0.80 of the sample")
        if len(counts) < 6 or vmax < 4:
            fail(f"{name}: degenerate count raster (distinct={len(counts)}, max={vmax})")
        # structural sanity: the raster is not made of repeated identical rows
        L = dims["LINE_SAMPLES"]
        with sample.open("rb") as fs:
            fs.seek((dims["LINES"] // 2) * L)
            mid = fs.read(4 * L)
        if len({mid[i * L:(i + 1) * L] for i in range(4)}) < 2:
            fail(f"{name}: central rows are identical")
        total += n
        print(f"ok {name} shape={dims['LINES']}x{L} max={vmax} zero_frac={zero_frac:.4f} "
              f"distinct={len(counts)} top={top_v}:{top_c / n:.4f}")

    if len(rows) != series["sample_count"] or total != series["total_size_bytes"]:
        fail(f"realized samples/bytes {len(rows)}/{total} != manifest "
             f"{series['sample_count']}/{series['total_size_bytes']}")
    print(f"verify ok samples={len(rows)} total_bytes={total}")


if __name__ == "__main__":
    main()
