#!/usr/bin/env python3
"""Independent verification of the LCROSS NIR1 RAW frame samples (local files only).

Does not import lcross.py: the index is re-parsed as quoted CSV (csv module)
instead of fixed-width columns, labels are re-parsed with per-key regexes, and
the exclusion rule (dominant value >= 80% of pixels, < 8 distinct values,
byte-duplicate of an earlier emitted frame) is re-implemented here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_lcross_nir1_raw_video_frames_u8"
SERIES_ID = "nir1_raw_dn_u8"
BASE = "https://planetarydata.jpl.nasa.gov/img/data/lcross/LCRO_0001/"
FRAME = 486 * 720
INDEX_SHA = "934990e5f435c04a8960b36bca54a08f8d12fc324ce5f6dc2e8eabc7c316907d"
REQUIRED_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def label_value(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*\"?([^\"\r\n]*?)\"?\s*$", text, re.M)
    if not m:
        fail(f"label key {key} missing")
    return m.group(1).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    data_dir, recipe = a.data_dir, a.recipe_dir
    dl = data_dir / "downloads" / DATASET_ID

    # 1. Re-derive the selection from the index as CSV.
    tab = (dl / "index" / "NIR1_RAW_INDEX.TAB").read_bytes()
    if hashlib.sha256(tab).hexdigest() != INDEX_SHA:
        fail("index SHA-256 differs from pin")
    recs = list(csv.reader(tab.decode("ascii").splitlines()))
    if len(recs) != 1987 or any(len(r) != 13 for r in recs):
        fail("index is not 1987 rows x 13 columns")
    sci = [[c.strip() for c in r] for r in recs if r[12].strip() != "TEST_IMAGE"]
    sci.sort(key=lambda r: (r[8], r[5]))
    chosen = sci[0::2]
    with open(recipe / "sources.tsv", newline="", encoding="ascii") as fh:
        src = list(csv.DictReader(fh, delimiter="\t"))
    if [r[5] for r in chosen] != [s["product_id"] for s in src] or len(src) != 950:
        fail("sources.tsv does not equal every 2nd non-TEST_IMAGE index row")
    for r, s in zip(chosen, src):
        if r[12] not in ("MOON", "EARTH") or s["img_url"] != BASE + r[3].rstrip("/") + "/" + r[5] + ".IMG":
            fail(f"bad selection row {r[5]}")

    # 2. Re-derive every frame, apply the exclusion rule, compare with the index.
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="ascii").splitlines()]
    by_product = {r["source_product"]: r for r in rows}
    if len(by_product) != len(rows):
        fail("duplicate source_product in index")
    seen = set()
    expected_emit = []
    excluded = 0
    for s in src:
        stem = s["product_id"]
        raw = (dl / "frames" / f"{stem}.IMG").read_bytes()
        lab = (dl / "frames" / f"{stem}.LBL").read_text(encoding="ascii")
        if len(raw) != FRAME:
            fail(f"{stem}.IMG size {len(raw)}")
        for key, val in (("RECORD_BYTES", "720"), ("FILE_RECORDS", "486"), ("LINES", "486"),
                         ("LINE_SAMPLES", "720"), ("SAMPLE_BITS", "8"), ("BANDS", "1"),
                         ("SAMPLE_TYPE", "MSB_UNSIGNED_INTEGER"), ("INSTRUMENT_ID", "NIR1"),
                         ("PRODUCT_TYPE", "RAW_IMAGE"), ("TARGET_NAME", s["target_name"]),
                         ("LCROSS:NIR_ENHANCEMENT_MODE", "OFF"), ("^IMAGE", f"{stem}.IMG")):
            if label_value(lab, key) != val:
                fail(f"{stem}.LBL {key}={label_value(lab, key)!r}")
        counts = [0] * 256
        for b in raw:
            counts[b] += 1
        distinct = sum(1 for c in counts if c)
        dom = max(counts) / FRAME
        digest = hashlib.sha256(raw).hexdigest()
        if dom >= 0.80 or distinct < 8 or digest in seen:
            excluded += 1
            if stem in by_product:
                fail(f"{stem} should have been excluded")
            continue
        seen.add(digest)
        expected_emit.append(stem)
        r = by_product.get(stem)
        if r is None:
            fail(f"{stem} missing from index")
        out = data_dir / r["sample_path"]
        if out.read_bytes() != raw:
            fail(f"{stem} sample bytes differ from the source raster")
        lo = min(i for i in range(256) if counts[i])
        hi = max(i for i in range(256) if counts[i])
        if (r["min"], r["max"], r["distinct_values"], r["sha256"]) != (lo, hi, distinct, digest):
            fail(f"{stem} index stats differ")
        if abs(r["dominant_fraction"] - round(dom, 6)) > 1e-9:
            fail(f"{stem} dominant_fraction differs")
        if hi == lo:
            fail(f"{stem} constant frame")

    if [r["source_product"] for r in rows] != expected_emit:
        fail("index order/content differs from re-derived emission list")
    for r in rows:
        for k in REQUIRED_KEYS:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != \
                (DATASET_ID, SERIES_ID, "uint", 8, "little", 1, FRAME, FRAME):
            fail(f"index row fields wrong for {r['source_product']}")
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail("bad sample_path")
    files = sorted((data_dir / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if len(files) != len(rows):
        fail(f"{len(files)} sample files vs {len(rows)} index rows")

    # 3. Manifest totals must match the realized output.
    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    ser = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    if len(rows) < 20 or total < 100_000:
        fail("below floor")
    phases = {r["mission_phase"] for r in rows}
    print(f"verify_ok emitted={len(rows)} excluded={excluded} total_bytes={total} phases={sorted(phases)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
