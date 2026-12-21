#!/usr/bin/env python3
"""Independent verifier for usgs_pnsp_epest_county_pesticide_use_high_hg_u32.

Re-derives every annual sample from the downloaded text without importing the
build code. It uses str.splitlines plus a positional rsplit, and integer-only
string arithmetic for the kg -> hg conversion instead of Decimal. Then it
checks bytes, index fields, the exact 21-year set, the missing-value policy
(California dropped, blank HIGH skipped), degeneracy, single-value fill,
floors, the 1 GB cap, u32 headroom use and the manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "usgs_pnsp_epest_county_pesticide_use_high_hg_u32"
SERIES_ID = "epest_high_hg_u32"
YEARS = list(range(1992, 2013))
EXPECTED_HEADER = ["COMPOUND", "YEAR", "STATE_FIPS_CODE", "COUNTY_FIPS_CODE",
                   "EPEST_LOW_KG", "EPEST_HIGH_KG"]
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print("VERIFY FAIL:", msg, file=sys.stderr)
    sys.exit(1)


def hg(s: str, where: str) -> int:
    whole, dot, frac = s.partition(".")
    if not whole or not whole.isdigit() or not whole.isascii():
        fail(f"{where}: bad integer part {s!r}")
    if dot and (len(frac) != 1 or not frac.isdigit()):
        fail(f"{where}: fraction must be exactly one digit when present {s!r}")
    v = int(whole) * 10 + (int(frac) if dot else 0)
    if v > 0xFFFFFFFF:
        fail(f"{where}: {s!r} overflows uint32 hg")
    return v


def rederive(path: str, year: int):
    with open(path, "r", encoding="ascii", newline="") as fh:
        lines = fh.read().splitlines()
    if lines[0].split("\t") != EXPECTED_HEADER:
        fail(f"{path}: header mismatch")
    out, ca, blank = [], 0, 0
    for i, line in enumerate(lines[1:], start=2):
        if line == "":
            fail(f"{path}:{i}: empty line")
        parts = line.rsplit("\t", 5)
        if len(parts) != 6 or "\t" in parts[0]:
            fail(f"{path}:{i}: field count")
        comp, y, st, co, lo, hi = parts
        if int(y) != year:
            fail(f"{path}:{i}: year {y}")
        if st == "06":
            ca += 1
            continue
        if hi == "":
            blank += 1
            continue
        if lo != "":
            hg(lo, f"{path}:{i}:LOW")
        out.append(hg(hi, f"{path}:{i}:HIGH"))
    return out, ca, blank


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ms = prim[0]
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"]) != ("uint", 32, "little"):
        fail("manifest dtype mismatch")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    if [r.get("year") for r in idx] != YEARS:
        fail(f"index years {[r.get('year') for r in idx]} != 1992..2012")
    with open(os.path.join(root, "index", DATASET_ID, "build_report.json")) as fh:
        report = json.load(fh)
    rep_by_year = {r["year"]: r for r in report["years"]}

    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    if len(on_disk) != len(YEARS):
        fail(f"{len(on_disk)} files in {sdir}, expected {len(YEARS)}")

    total_vals = total_bytes = gt16 = 0
    max_all = 0
    sizes = []
    for r in idx:
        missing = INDEX_KEYS - r.keys()
        if missing:
            fail(f"index row missing {missing}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"],
                r["endianness"], r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"index row fields wrong: {r}")
        year = r["year"]
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/epest_county_high_{year}.bin":
            fail(f"unexpected sample_path {r['sample_path']}")
        src = os.path.join(root, "downloads", DATASET_ID, f"EPest.county.estimates.{year}.txt")
        expect, ca, blank = rederive(src, year)
        n = len(expect)
        with open(os.path.join(root, r["sample_path"]), "rb") as fh:
            got = fh.read()
        if len(got) != 4 * n or r["value_count"] != n or r["sample_size_bytes"] != 4 * n:
            fail(f"{year}: size/count mismatch got {len(got)} bytes, expected {n} values")
        packed = struct.pack(f"<{n}I", *expect)
        if hashlib.sha256(packed).digest() != hashlib.sha256(got).digest():
            fail(f"{year}: sample bytes differ from independent re-derivation")
        rep = rep_by_year[year]
        if rep["ca_rows_dropped"] != ca or rep["blank_high_skipped"] != blank or rep["kept"] != n:
            fail(f"{year}: build_report counts differ (ca {ca}, blank {blank}, kept {n})")
        lo, hi = min(expect), max(expect)
        if lo == hi:
            fail(f"{year}: constant sample")
        if (r.get("min"), r.get("max")) != (lo, hi):
            fail(f"{year}: index min/max mismatch")
        counts = {}
        for v in expect:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values()) / n
        if top >= 0.80:
            fail(f"{year}: one value fills {top:.1%}")
        if len(counts) < 1000:
            fail(f"{year}: only {len(counts)} distinct values")
        g = sum(1 for v in expect if v > 65535)
        if g == 0:
            fail(f"{year}: no value above 65535; u32 not needed")
        gt16 += g
        max_all = max(max_all, hi)
        total_vals += n
        total_bytes += 4 * n
        sizes.append(n)
        print(f"ok {year}: values={n} ca_dropped={ca} blank_high={blank} distinct={len(counts)} "
              f"top_fill={top:.4f} max={hi} share>65535={g / n:.4f}")

    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total_vals < 10000 and total_bytes < 100000:
        fail("below aggregate floor")
    if median < 1000:
        fail("median sample below 1,000 values")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    if ms["sample_count"] != len(idx) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
             f"!= realized {len(idx)}/{total_bytes}")
    print(f"verify ok: samples={len(idx)} values={total_vals} bytes={total_bytes} "
          f"median_values={median} max_hg={max_all} max_bits={max_all.bit_length()} "
          f"share>65535={gt16 / total_vals:.4f}")


if __name__ == "__main__":
    main()
