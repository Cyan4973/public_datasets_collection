#!/usr/bin/env python3
"""Independent verifier for ooi_cp10cnsm_ifcb199_plankton_roi_images_u8.

Does not import scripts/ifcb.py. Re-hashes the downloads against
download_plan.tsv, re-parses every .hdr/.adc with csv.DictReader keyed by the
.hdr ADCFileFormat names, re-slices every ROI from the .roi file, and compares
byte-for-byte with the emitted sample files and the index. Also checks the
manifest totals and rejects degenerate output.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ooi_cp10cnsm_ifcb199_plankton_roi_images_u8"
SERIES_ID = "ifcb199_roi_pixels_u8"
SETTINGS = {"cameraGain": "6", "binarizeThreshold": "8", "minimumBlobArea": "2000",
            "blobXgrowAmount": "20", "blobYgrowAmount": "5", "imagerID": "199",
            "sampleType": "Normal", "FileComment": "CP10CNSM-00001 deployment"}
EXPECTED_BINS = 36


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            b = fh.read(1 << 20)
            if not b:
                return h.hexdigest()
            h.update(b)


def read_hdr(path: Path) -> dict[str, str]:
    d = {}
    for line in path.read_text(encoding="ascii").splitlines():
        k, sep, v = line.partition(":")
        if sep:
            d[k.strip()] = v.strip()
    return d


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    recipe = Path(a.recipe_dir)
    dl = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID

    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    series = series[0]

    with (recipe / "sources.tsv").open(newline="", encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    if len(sources) != EXPECTED_BINS or len({s["pid"] for s in sources}) != EXPECTED_BINS:
        fail(f"sources.tsv must list {EXPECTED_BINS} distinct bins")

    with (dl / "download_plan.tsv").open(newline="", encoding="utf-8") as fh:
        plan = {r["filename"]: r for r in csv.DictReader(fh, delimiter="\t")}
    if len(plan) != 3 * EXPECTED_BINS:
        fail(f"download_plan.tsv has {len(plan)} files")
    for name, row in plan.items():
        p = dl / name
        if not p.is_file() or p.stat().st_size != int(row["size_bytes"]) or sha256(p) != row["sha256"]:
            fail(f"download {name} missing or differs from download_plan.tsv")

    index_rows = []
    with (root / "index" / DATASET_ID / "samples.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            index_rows.append(json.loads(line))
    by_bin: dict[str, list[dict]] = {}
    for r in index_rows:
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"bad index header fields: {r['sample_path']}")
        if r["sample_size_bytes"] != r["value_count"] or r["value_count"] != r["roi_width"] * r["roi_height"]:
            fail(f"index size fields inconsistent: {r['sample_path']}")
        by_bin.setdefault(r["bin_pid"], []).append(r)

    total_bytes = 0
    sizes = []
    hist = [0] * 256
    constant = 0
    seen_paths = set()
    for src in sources:
        pid = src["pid"]
        hdr = read_hdr(dl / f"{pid}.hdr")
        for k, v in SETTINGS.items():
            if hdr.get(k) != v:
                fail(f"{pid}: hdr {k}={hdr.get(k)!r} expected {v!r}")
        fields = [x.strip() for x in hdr["ADCFileFormat"].split(",")]
        roi = (dl / f"{pid}.roi").read_bytes()
        expected = []
        offset = 0
        with (dl / f"{pid}.adc").open(newline="", encoding="ascii") as fh:
            for n, rec in enumerate(csv.DictReader(fh, fieldnames=fields), 1):
                if None in rec or any(v is None for v in rec.values()):
                    fail(f"{pid}: adc row {n} column count")
                w, h, start = int(rec["RoiWidth"]), int(rec["RoiHeight"]), int(rec["StartByte"])
                if w == 0:
                    continue
                if start != offset or start + w * h > len(roi) or h <= 0:
                    fail(f"{pid}: adc row {n} ROI not contiguous/in bounds")
                expected.append((n, w, h, start))
                offset = start + w * h
        if offset != len(roi):
            fail(f"{pid}: ROIs do not cover the .roi file")
        if len(expected) != int(hdr["roiCount"]) or len(expected) != int(src["num_images"]):
            fail(f"{pid}: ROI count {len(expected)} vs hdr {hdr['roiCount']} vs pinned {src['num_images']}")
        rows = by_bin.pop(pid, [])
        if len(rows) != len(expected):
            fail(f"{pid}: index has {len(rows)} rows, expected {len(expected)}")
        shapes = set()
        for (n, w, h, start), r in zip(expected, rows):
            want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{pid}/{pid}_{n:05d}.bin"
            if r["sample_path"] != want_path or r["adc_row"] != n or r["roi_width"] != w or r["roi_height"] != h:
                fail(f"{pid}: index row mismatch at adc row {n}")
            data = (root / want_path).read_bytes()
            if data != roi[start:start + w * h]:
                fail(f"{want_path}: bytes differ from .roi slice")
            lo, hi = min(data), max(data)
            if (lo, hi) != (r["min"], r["max"]):
                fail(f"{want_path}: index min/max mismatch")
            if lo == hi:
                constant += 1
            for v in set(data):
                hist[v] += data.count(bytes((v,)))
            seen_paths.add(want_path)
            shapes.add((w, h))
            sizes.append(len(data))
            total_bytes += len(data)
        if len(shapes) < 2:
            fail(f"{pid}: all ROIs share one shape (degenerate)")
    if by_bin:
        fail(f"index rows for unknown bins: {sorted(by_bin)[:3]}")

    on_disk = set()
    for dirpath, _dirs, files in os.walk(sample_dir):
        for f in files:
            on_disk.add(str((Path(dirpath) / f).relative_to(root)))
    if on_disk != seen_paths:
        fail(f"sample tree has {len(on_disk - seen_paths)} unindexed / {len(seen_paths - on_disk)} missing files")

    n = len(sizes)
    if n != series["sample_count"] or total_bytes != series["total_size_bytes"]:
        fail(f"realized {n} samples / {total_bytes} bytes != manifest {series['sample_count']} / {series['total_size_bytes']}")
    pinned_roi = sum(int(s["roi_bytes"]) for s in sources)
    if total_bytes != pinned_roi:
        fail(f"sample bytes {total_bytes} != pinned .roi bytes {pinned_roi}")
    median = statistics.median(sizes)
    distinct = sum(1 for c in hist if c)
    mode_share = max(hist) / total_bytes
    if median < 1000:
        fail(f"median sample {median} values below floor")
    if constant > n // 1000:
        fail(f"{constant} constant ROIs")
    if distinct < 64 or mode_share > 0.5:
        fail(f"degenerate pixel distribution: distinct={distinct} mode_share={mode_share:.3f}")
    print(json.dumps({"samples": n, "bytes": total_bytes, "median_values": median, "min_values": min(sizes),
                      "max_values": max(sizes), "constant_rois": constant, "distinct_pixel_values": distinct,
                      "pixel_mode_share": round(mode_share, 4)}))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
