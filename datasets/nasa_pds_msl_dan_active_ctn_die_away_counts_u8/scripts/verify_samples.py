#!/usr/bin/env python3
"""Independent verifier for nasa_pds_msl_dan_active_ctn_die_away_counts_u8.

Re-derives every sample from the local EDR products by byte slicing (no
struct, no shared code with dan_edr.py): for each 4240-byte row with
ACCUM_TIME >= 100, the 2048-byte CTN_SPECTRUM slice at offset 138 must have
all-zero high bytes (value <= 255) and its low bytes are the sample values.
Re-applies the same product exclusion rules (incl. LEVELS byte 129 == 0xF0 on
every kept row and NUM_NORM_PULSES bytes 122-123 >= 10 on at least one), checks the excluded list, the
index fields, manifest totals, floors and degeneracy.
"""
import argparse
import collections
import csv
import json
import os
import re
import sys
import tomllib

ROW = 4240
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def label_rows(path):
    text = open(path, encoding="latin-1").read()
    fr = re.search(r"^FILE_RECORDS\s*=\s*(\d+)\s*$", text, re.M)
    rows = re.search(r"^\s+ROWS\s*=\s*(\d+)\s*$", text, re.M)
    rb = re.search(r"^RECORD_BYTES\s*=\s*(\d+)\s*$", text, re.M)
    if not (fr and rows and rb) or fr.group(1) != rows.group(1) or rb.group(1) != str(ROW):
        fail(f"label {path}: FILE_RECORDS/ROWS/RECORD_BYTES inconsistent")
    if "DAN_EDR_ACTIV.FMT" not in text or "DAN_ACTIVE" not in text:
        fail(f"label {path}: not a DAN active product")
    return int(rows.group(1))


def derive(data, nrows):
    if len(data) != nrows * ROW:
        return "size_not_rows_x_4240", None, 0
    out = bytearray()
    kept = 0
    bad_frame = bad_bin = bad_levels = over = False
    pulsing = False
    for o in range(0, len(data), ROW):
        acc = data[o + 126] * 256 + data[o + 127]
        if acc < 100:
            continue
        kept += 1
        if data[o + 90] != 2:
            bad_frame = True
        if data[o + 130] != 10 or data[o + 131] != 71:
            bad_bin = True
        if data[o + 129] != 0xF0:  # LEVELS: HV1 low, HV2 low, discriminators low
            bad_levels = True
        if data[o + 122] * 256 + data[o + 123] >= 10:  # NUM_NORM_PULSES
            pulsing = True
        sl = data[o + 138:o + 2186]
        if any(sl[0::2]):
            over = True
        out += sl[1::2]
    if kept == 0:
        return "no_full_accumulation_rows", None, 0
    if bad_frame:
        return "frame_type_not_active", None, kept
    if bad_bin:
        return "binning_not_10_71", None, kept
    if bad_levels:
        return "detector_levels_not_240", None, kept
    if not pulsing:
        return "png_not_pulsing", None, kept
    if over:
        return "value_above_255", None, kept
    if out.count(0) == len(out):
        return "all_zero_ctn", None, kept
    return "ok", bytes(out), kept


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    a = ap.parse_args()
    man = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    if man["dataset_id"] != a.dataset_id:
        fail("manifest dataset_id mismatch")
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    ser = series[0]
    sid = ser["id"]
    dl = os.path.join(a.data_root, "downloads", a.dataset_id)
    idir = os.path.join(a.data_root, "index", a.dataset_id)
    sdir = os.path.join(a.data_root, ser["output_path"])
    with open(os.path.join(a.recipe_dir, "sources.tsv"), newline="", encoding="ascii") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    index = [json.loads(l) for l in open(os.path.join(idir, "samples.jsonl"), encoding="ascii")]
    excluded = [json.loads(l) for l in open(os.path.join(idir, "excluded_products.jsonl"), encoding="ascii")]
    by_product = {r["product"]: r for r in index}
    excl_by_product = {r["product"]: r["reason"] for r in excluded}
    if len(by_product) != len(index) or len(excl_by_product) != len(excluded):
        fail("duplicate products in index or excluded list")
    seen_files = set()
    hist = collections.Counter()
    sizes = []
    total = 0
    for src in sources:
        prod = src["product"]
        base = os.path.join(dl, src["rel_dir"], prod)
        data = open(base + ".dat", "rb").read()
        if len(data) != int(src["dat_bytes"]):
            fail(f"{prod}: size differs from sources.tsv")
        status, payload, kept = derive(data, label_rows(base + ".lbl"))
        if status != "ok":
            if excl_by_product.get(prod) != status or prod in by_product:
                fail(f"{prod}: expected exclusion {status}, index says "
                     f"{excl_by_product.get(prod)} / in-index={prod in by_product}")
            continue
        if prod in excl_by_product or prod not in by_product:
            fail(f"{prod}: should be a sample")
        row = by_product[prod]
        for k in REQUIRED:
            if k not in row:
                fail(f"{prod}: index field {k} missing")
        rel = os.path.join("samples", a.dataset_id, sid, prod + ".bin")
        exp = {"dataset_id": a.dataset_id, "series_id": sid, "sample_path": rel, "numeric_kind": "uint",
               "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
               "sample_size_bytes": len(payload), "value_count": len(payload),
               "shape": [kept, 64, 16], "min": min(payload), "max": max(payload), "rows_kept": kept}
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"{prod}: index {k}={row.get(k)!r}, expected {v!r}")
        if row.get("levels_min") != 240 or row.get("levels_max") != 240 \
                or not isinstance(row.get("num_norm_pulses_max"), int) or row["num_norm_pulses_max"] < 10:
            fail(f"{prod}: index levels/num_norm_pulses fields inconsistent with kept rules")
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != payload:
            fail(f"{prod}: sample bytes differ from re-derivation")
        if len(set(payload)) < 2:
            fail(f"{prod}: constant sample")
        seen_files.add(prod + ".bin")
        hist.update(payload)
        sizes.append(len(payload))
        total += len(payload)
    if len(by_product) + len(excl_by_product) != len(sources):
        fail("index + excluded do not cover sources.tsv exactly")
    on_disk = set(os.listdir(sdir))
    if on_disk != seen_files:
        fail(f"sample directory has {len(on_disk - seen_files)} extra / {len(seen_files - on_disk)} missing files")
    if ser["sample_count"] != len(sizes) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(sizes)}/{total}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total < 100_000 or median < 1000:
        fail(f"below floor total={total} median={median}")
    if total > 1_000_000_000:
        fail("above 1 GB cap")
    mode_v, mode_n = hist.most_common(1)[0]
    if len(hist) < 8:
        fail(f"only {len(hist)} distinct values")
    if mode_n / total >= 0.8:
        fail(f"mode value {mode_v} has share {mode_n / total:.3f} >= 0.8")
    print(json.dumps({"samples": len(sizes), "excluded": len(excluded),
                      "excluded_reasons": dict(collections.Counter(excl_by_product.values())),
                      "total_bytes": total, "median_values": median, "global_max": max(hist),
                      "distinct_values": len(hist), "mode_value": mode_v,
                      "mode_share": round(mode_n / total, 4)}, sort_keys=True))
    print("verify ok")


if __name__ == "__main__":
    main()
