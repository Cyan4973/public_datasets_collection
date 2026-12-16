#!/usr/bin/env python3
"""Independent verification of psp_wispr_inner_l1_binned_dn_i32 (no network).

Does not import wispr_fits, check_payload or build. For every pinned frame it re-reads the
local FITS file, re-checks SHA-256 (download_plan.tsv) and MD5 (pinned ETag), walks the
header cards itself, re-checks the regime keywords, decodes the image with struct
(big-endian int32), re-applies the same degeneracy rules as build.py with its own code,
and requires the kept set to equal the index. Each kept sample is byte-compared with the
re-derived little-endian image and every index field is re-checked. Manifest totals,
scope (>= 120 frames, >= 9 encounters with >= 10 each) and width use are checked:
the share of pixels above 65535 is reported per sample and overall, and the overall share
must be >= 2%.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "psp_wispr_inner_l1_binned_dn_i32"
SERIES_ID = "wispr_inner_l1_binned_dn_i32"
WIDTH, HEIGHT = 960, 1024
N = WIDTH * HEIGHT
SATVAL = 524287
EXPECT = {"BITPIX": "32", "NAXIS": "2", "NAXIS1": "960", "NAXIS2": "1024", "DETECTOR": "1",
          "NBIN1": "2", "NBIN2": "2", "NSUMEXP": "5", "NSUMBAD": "0", "VERSION": "1",
          "LEVEL": "'L1      '", "COMPRESS": "'Lossless'", "GAINMODE": "'LOW     '",
          "GAINCMD": "8", "OFFSET": "2238", "INSTRUME": "'WISPR   '", "DATAZER": "0"}
EXPECT_NUM = {"NBIN": 4.0, "BSCALE": 1.0, "BZERO": 0.0}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def header_cards(blob: bytes) -> tuple[dict, int]:
    cards = {}
    for i in range(0, len(blob), 80):
        c = blob[i:i + 80].decode("ascii")
        if c.startswith("END" + " " * 5):
            return cards, ((i + 80 + 2879) // 2880) * 2880
        if c[8:10] == "= ":
            val = c[10:]
            if val.lstrip().startswith("'"):
                v = val.strip()
                val = v[:v.index("'", 1) + 1]
            else:
                val = val.split("/")[0].strip()
            cards[c[:8].strip()] = val
    fail("no END card")
    return {}, 0


def degenerate(vals: tuple) -> list[str]:
    counts: dict = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    out = []
    if max(counts.values()) / N > 0.005:
        out.append("dominant")
    if len(counts) < 10000:
        out.append("distinct")
    for y in range(HEIGHT):
        row = vals[y * WIDTH:(y + 1) * WIDTH]
        if min(row) == max(row):
            out.append("constant row")
            break
    for x in range(WIDTH):
        col = vals[x::WIDTH]
        if min(col) == max(col):
            out.append("constant col")
            break
    run, longest = 1, 1
    for a, b in zip(vals, vals[1:]):
        run = run + 1 if a == b else 1
        longest = max(longest, run)
    if longest >= 64:
        out.append("run")
    if counts.get(SATVAL, 0) / N > 0.01:
        out.append("saturated")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe", type=Path, required=True)
    a = ap.parse_args()
    root, recipe = a.data_root, a.recipe
    sources = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    plan = {r["filename"]: r for r in csv.DictReader(
        open(root / "downloads" / DATASET_ID / "download_plan.tsv", newline=""), delimiter="\t")}
    index = [json.loads(line) for line in open(root / "index" / DATASET_ID / "samples.jsonl")]
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    by_key = {e["source_key"]: e for e in index}
    if len(by_key) != len(index):
        fail("duplicate source keys in index")
    if len({e["sample_sha256"] for e in index}) != len(index):
        fail("duplicate sample payloads")

    kept, total_gt, total_vals, enc_count = [], 0, 0, {}
    for r in sources:
        blob = (root / "downloads" / DATASET_ID / "fits" / r["filename"]).read_bytes()
        if len(blob) != 3954240:
            fail(f"{r['filename']} size")
        if hashlib.sha256(blob).hexdigest() != plan[r["filename"]]["sha256"]:
            fail(f"{r['filename']} sha256")
        if hashlib.md5(blob).hexdigest() != r["md5_etag"]:
            fail(f"{r['filename']} md5")
        cards, off = header_cards(blob[:20160])
        if off != 20160:
            fail(f"{r['filename']} data offset {off}")
        for k, v in EXPECT.items():
            if cards.get(k) != v:
                fail(f"{r['filename']} {k}={cards.get(k)!r}")
        for k, v in EXPECT_NUM.items():
            if float(cards[k]) != v:
                fail(f"{r['filename']} {k}={cards[k]}")
        if cards.get("FILENAME") != f"'{r['filename']}'":
            fail(f"{r['filename']} FILENAME card")
        vals = struct.unpack(f">{N}i", blob[20160:20160 + 4 * N])
        if any(blob[20160 + 4 * N:]):
            fail(f"{r['filename']} padding")
        if min(vals) <= 0 or max(vals) > SATVAL:
            fail(f"{r['filename']} range {min(vals)}..{max(vals)}")
        if max(vals) != int(float(cards["DATAMAX"])) or min(vals) != int(float(cards["DATAMIN"])):
            fail(f"{r['filename']} DATAMIN/DATAMAX disagree with pixels")
        bad = degenerate(vals)
        e = by_key.get(r["key"])
        if bad:
            if e is not None:
                fail(f"{r['filename']} is degenerate ({bad}) but indexed")
            print(f"dropped {r['filename']}: {bad}")
            continue
        if e is None:
            fail(f"{r['filename']} passes all checks but is missing from the index")
        payload = struct.pack(f"<{N}i", *vals)
        sample = root / e["sample_path"]
        if sample.read_bytes() != payload:
            fail(f"{e['sample_path']} differs from re-derived image")
        gt = sum(1 for v in vals if v > 65535)
        gt15 = sum(1 for v in vals if v > 32767)
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                  "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                  "sample_size_bytes": 4 * N, "value_count": N, "min": min(vals), "max": max(vals),
                  "sample_sha256": hashlib.sha256(payload).hexdigest(),
                  "source_sha256": plan[r["filename"]]["sha256"],
                  "frac_gt_65535": round(gt / N, 6), "frac_gt_32767": round(gt15 / N, 6),
                  "encounter": r["encounter"]}
        for k, v in expect.items():
            if e.get(k) != v:
                fail(f"{e['sample_path']} index {k}={e.get(k)!r} expected {v!r}")
        if not e["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"bad sample_path {e['sample_path']}")
        print(f"ok {r['filename']} enc={r['encounter']} max={max(vals)} frac>65535={gt / N:.4f} "
              f"frac>32767={gt15 / N:.4f}")
        kept.append(e)
        total_gt += gt
        total_vals += N
        enc_count[r["encounter"]] = enc_count.get(r["encounter"], 0) + 1

    if len(kept) != len(index):
        fail(f"index has {len(index)} rows, re-derived kept set has {len(kept)}")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest series")
    total_bytes = sum(e["sample_size_bytes"] for e in index)
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    if len(kept) < 120 or len(enc_count) < 9 or min(enc_count.values()) < 10:
        fail(f"scope: {len(kept)} frames, encounters {enc_count}")
    overall = total_gt / total_vals
    print(f"per_encounter={dict(sorted(enc_count.items()))}")
    print(f"overall_frac_gt_65535={overall:.4f} min_sample={min(e['frac_gt_65535'] for e in kept):.4f} "
          f"max_sample={max(e['frac_gt_65535'] for e in kept):.4f}")
    if overall < 0.02:
        fail(f"width use collapsed: overall share above 65535 is {overall:.4f}")
    print(f"VERIFY OK samples={len(kept)} bytes={total_bytes}")


if __name__ == "__main__":
    main()
