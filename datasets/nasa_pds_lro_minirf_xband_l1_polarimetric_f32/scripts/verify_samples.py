#!/usr/bin/env python3
"""Independent verification of nasa_pds_lro_minirf_xband_l1_polarimetric_f32.

Does not import scripts/minirf.py. For every pinned strip it re-reads the label
with its own regex parser, re-checks the image size and MD5, decodes the raster
with struct.iter_unpack, requires MISSION_PHASE_NAME = "NOMINAL MISSION", re-applies the exclusion rules (any non-finite value;
all-four-bands-zero fill share > 0.25), re-derives each band sample by byte
slicing (4 bytes every 16) and compares it with the emitted sample. It also
checks the index rows, the manifest totals, the acceptance floors and rejects
degenerate band samples.
"""
import argparse
import array
import collections
import hashlib
import json
import math
import os
import re
import statistics
import struct
import sys
import tomllib

SERIES = ["h_receive_intensity_f32", "v_receive_intensity_f32", "cross_power_real_f32", "cross_power_imag_f32"]
BAND_NAMES = ["H RECEIVE INTENSITY", "V RECEIVE INTENSITY",
              "CROSS POWER INTENSITY (REAL)", "CROSS POWER INTENSITY (IMAGINARY)"]
CUTOFF = "2010-12-26T00:00:00"
FILL_LIMIT = 0.25


def fail(msg):
    print("FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def label_fields(text, product):
    flat = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    m = re.search(r"OBJECT = IMAGE (.*?) END_OBJECT = IMAGE", flat)
    if not m:
        fail(product + ": no IMAGE object")
    img = m.group(1)
    head = flat[:m.start()]

    def get(block, key):
        mm = re.search(r"(?:^| )" + re.escape(key) + r" = (\"[^\"]*\"|\((?: ?\"[^\"]*\" ?,?)+ ?\)|\S+)", block)
        if not mm:
            fail("%s: label lacks %s" % (product, key))
        return mm.group(1).strip('"')

    f = {
        "mode": get(head, "INSTRUMENT_MODE_ID"),
        "start": get(head, "START_TIME"),
        "phase": " ".join(get(head, "MISSION_PHASE_NAME").split()),
        "incidence": float(get(head, "INCIDENCE_ANGLE").split("<")[0]),
        "freq": float(get(head, "CENTER_FREQUENCY").split("<")[0]),
        "product_id": get(head, "PRODUCT_ID"),
        "lines": int(get(img, "LINES")),
        "line_samples": int(get(img, "LINE_SAMPLES")),
        "sample_type": get(img, "SAMPLE_TYPE"),
        "sample_bits": int(get(img, "SAMPLE_BITS")),
        "bands": int(get(img, "BANDS")),
        "storage": get(img, "BAND_STORAGE_TYPE"),
        "band_names": re.findall(r'"([^"]*)"', get(img, "BAND_NAME")),
    }
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    a = ap.parse_args()
    did = a.dataset_id
    dl = os.path.join(a.data_root, "downloads", did)
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="ascii") as fh:
        lines = fh.read().splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:]]
    if len(sources) != 90:
        fail("expected 90 pinned strips, found %d" % len(sources))

    index_path = os.path.join(a.data_root, "index", did, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(index_path, encoding="ascii") if ln.strip()]
    by_key = {}
    for r in rows:
        key = (r["series_id"], os.path.basename(r["sample_path"])[:-4])
        if key in by_key:
            fail("duplicate index row %r" % (key,))
        by_key[key] = r
    excluded_listed = {e["product"]: e for e in json.load(open(os.path.join(a.data_root, "index", did, "excluded.json")))}

    kept = []
    excluded = []
    totals = collections.defaultdict(lambda: [0, 0])
    for n, s in enumerate(sources, 1):
        p = s["product"]
        d = os.path.join(dl, s["rel_dir"])
        lab = label_fields(open(os.path.join(d, p + ".lbl"), encoding="latin-1").read(), p)
        L, S = lab["lines"], lab["line_samples"]
        if lab["product_id"] != p.upper() or lab["mode"] != "BASELINE_X" or not 7130 <= lab["freq"] <= 7150:
            fail(p + ": not an X-band BASELINE_X product")
        if lab["sample_type"] != "PC_REAL" or lab["sample_bits"] != 32 or lab["bands"] != 4 \
                or lab["storage"] != "SAMPLE_INTERLEAVED" or [" ".join(x.split()) for x in lab["band_names"]] != BAND_NAMES:
            fail(p + ": raster layout differs from 4-band PC_REAL sample-interleaved")
        if lab["phase"] != "NOMINAL MISSION":
            fail("%s: MISSION_PHASE_NAME %r is not NOMINAL MISSION" % (p, lab["phase"]))
        if not lab["start"] < CUTOFF or not 43.0 <= lab["incidence"] <= 57.0:
            fail(p + ": start time or incidence outside the recipe scope")
        if (L, S) != (int(s["lines"]), int(s["line_samples"])):
            fail(p + ": label raster differs from sources.tsv")
        raw = open(os.path.join(d, p + ".img"), "rb").read()
        if len(raw) != L * S * 16 or len(raw) != int(s["img_bytes"]):
            fail(p + ": image size differs from LINES*LINE_SAMPLES*16")
        if hashlib.md5(raw).hexdigest() != s["img_md5"]:
            fail(p + ": image MD5 differs from the pin")

        band_bytes = [b"".join(raw[i:i + 4] for i in range(4 * b, len(raw), 16)) for b in range(4)]
        band_vals = [array.array("f", bb) for bb in band_bytes]
        nonfinite = sum(sum(1 for x in v if math.isnan(x) or math.isinf(x)) for v in band_vals) \
            if any(any(map(math.isnan, v)) or any(map(math.isinf, v)) for v in band_vals) else 0
        fill = 0
        bad = 0
        if not nonfinite:
            for h, v, re_, im in struct.iter_unpack("<4f", raw):
                if h == 0.0 and v == 0.0 and re_ == 0.0 and im == 0.0:
                    fill += 1
                elif h >= 0.0 and v >= 0.0 and re_ * re_ + im * im > 1.01 * h * v:
                    bad += 1
        share = fill / (L * S)
        should_exclude = nonfinite > 0 or share > FILL_LIMIT
        present = [(sid, p) in by_key for sid in SERIES]
        if should_exclude:
            if any(present) or p not in excluded_listed:
                fail(p + ": should be excluded (nonfinite=%d fill=%.3f) but is emitted" % (nonfinite, share))
            excluded.append(p)
            print("excluded %d/%d %s nonfinite=%d fill=%.4f" % (n, len(sources), p, nonfinite, share))
            continue
        if not all(present) or p in excluded_listed:
            fail(p + ": should be emitted but is missing or listed as excluded")
        if bad > 0.01 * (L * S - fill):
            fail(p + ": cross-power bound |Re+jIm|^2 <= H*V violated in %d pixels" % bad)
        for b, sid in enumerate(SERIES):
            r = by_key[(sid, p)]
            path = os.path.join(a.data_root, r["sample_path"])
            data = open(path, "rb").read()
            if data != band_bytes[b]:
                fail("%s %s: sample bytes differ from the re-derived band" % (p, sid))
            vals = band_vals[b]
            want = {"dataset_id": did, "series_id": sid, "numeric_kind": "float", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": L * S * 4,
                    "value_count": L * S, "shape": [L, S], "band_index": b + 1, "band_name": BAND_NAMES[b],
                    "float_format": "ieee754"}
            for k, v in want.items():
                if r.get(k) != v:
                    fail("%s %s: index %s=%r expected %r" % (p, sid, k, r.get(k), v))
            if r["sample_path"] != "samples/%s/%s/%s.bin" % (did, sid, p):
                fail("%s %s: unexpected sample_path %s" % (p, sid, r["sample_path"]))
            lo, hi = min(vals), max(vals)
            if r["min"] != lo or r["max"] != hi:
                fail("%s %s: index min/max differ from stored float32" % (p, sid))
            if lo == hi:
                fail("%s %s: constant sample" % (p, sid))
            distinct = len(set(vals))
            if distinct < 1000:
                fail("%s %s: only %d distinct values" % (p, sid, distinct))
            zero_share = vals.count(0.0) / len(vals)
            if zero_share > 0.5:
                fail("%s %s: zero share %.3f" % (p, sid, zero_share))
            top_share = collections.Counter(vals[::7]).most_common(1)[0][1] / len(vals[::7])
            if top_share > 0.5:
                fail("%s %s: one value dominates (%.3f)" % (p, sid, top_share))
            if b < 2:
                neg = sum(1 for x in vals if x < 0.0)
                if neg > 0.01 * len(vals):
                    fail("%s %s: %d negative intensities" % (p, sid, neg))
            elif not (lo < 0.0 < hi):
                fail("%s %s: cross-power band is not two-signed" % (p, sid))
            if abs(r["zero_fill_share"] - round(share, 6)) > 1e-9:
                fail("%s %s: index zero_fill_share differs" % (p, sid))
            totals[sid][0] += 1
            totals[sid][1] += len(data)
        kept.append(p)
        print("ok %d/%d %s %dx%d fill=%.4f" % (n, len(sources), p, L, S, share))

    if set(excluded) != set(excluded_listed):
        fail("excluded.json lists %s, re-derived %s" % (sorted(excluded_listed), sorted(excluded)))
    if len(rows) != 4 * len(kept):
        fail("index has %d rows, expected %d" % (len(rows), 4 * len(kept)))
    if len(kept) < 50:
        fail("only %d strips kept" % len(kept))
    for sid in SERIES:
        sdir = os.path.join(a.data_root, "samples", did, sid)
        files = sorted(os.listdir(sdir))
        if files != sorted(p + ".bin" for p in kept):
            fail(sid + ": sample directory holds unexpected files")
    series = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES:
        m = series.get(sid)
        if m is None or m.get("role") != "primary":
            fail("manifest lacks primary series " + sid)
        if (m["sample_count"], m["total_size_bytes"]) != tuple(totals[sid]):
            fail("manifest %s: sample_count/total_size_bytes %s/%s, realized %d/%d" % (
                sid, m["sample_count"], m["total_size_bytes"], totals[sid][0], totals[sid][1]))
    counts = [r["value_count"] for r in rows]
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if statistics.median(counts) < 1000 or total_bytes < 100_000 or total_bytes > 1_000_000_000:
        fail("acceptance floor/cap violated")
    print("strips=%d kept=%d excluded=%d samples=%d primary_bytes=%d median_values=%d" % (
        len(sources), len(kept), len(excluded), len(rows), total_bytes, statistics.median(counts)))
    print("verify ok")


if __name__ == "__main__":
    main()
