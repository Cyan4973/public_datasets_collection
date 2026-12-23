#!/usr/bin/env python3
"""Independent verification of the KCC LASM uint8 samples.

Does not import the build decoder. For every index row it re-parses the source BMP header with
its own struct reads, re-reads each source row by seeking (row r of the sample = file row
height-1-r for bottom-up storage), compares it byte-for-byte with the sample, recomputes sha256,
histogram statistics and counts, and checks index fields and manifest totals.
"""
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "pangaea_kcc_colle_gnifetti_lasm_ice_microstructure_u8"
SERIES = "kcc_lasm_reflected_intensity_u8"
EXPECTED_LABELS = ["40_02", "48_21", "58_01", "75a_01", "76_41", "94_11", "100_21"]
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def manifest_totals(path):
    text = open(path, encoding="utf-8").read()
    sc = re.search(r"^sample_count\s*=\s*(\d+)", text, re.M)
    tb = re.search(r"^total_size_bytes\s*=\s*(\d+)", text, re.M)
    if not sc or not tb:
        fail("manifest lacks sample_count/total_size_bytes")
    return int(sc.group(1)), int(tb.group(1))


def main():
    data_root, manifest = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    idx = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx) if l.strip()]
    if [r.get("sample_label") for r in rows] != EXPECTED_LABELS:
        fail("index labels %s != %s" % ([r.get("sample_label") for r in rows], EXPECTED_LABELS))
    sums = {}
    for line in open(os.path.join(dl, "SHA256SUMS")):
        h, name = line.split()
        sums[name] = h
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(l + ".u8" for l in EXPECTED_LABELS):
        fail("unexpected files in sample dir: %s" % on_disk)
    total = 0
    digests = set()
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail("index row missing %s" % k)
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES, "uint", 8, "little", 1):
            fail("bad index typing in %s" % r["sample_label"])
        src = os.path.join(dl, r["source_file"])
        if r["source_file"] != "KCC_LASM_%s.bmp" % r["sample_label"] or r["source_file"] not in sums:
            fail("source file mismatch for %s" % r["sample_label"])
        # source checksum
        hs = hashlib.sha256()
        with open(src, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 24), b""):
                hs.update(blk)
        if hs.hexdigest() != sums[r["source_file"]]:
            fail("source sha256 mismatch %s" % r["source_file"])
        with open(src, "rb") as fh:
            head = fh.read(1146)
            if head[:2] != b"BM":
                fail("magic")
            off = struct.unpack("<I", head[10:14])[0]
            dib = struct.unpack("<I", head[14:18])[0]
            w, h = struct.unpack("<ii", head[18:26])
            bpp, comp = struct.unpack("<HI", head[28:34])
            if off != 1146 or dib != 108 or bpp != 8 or comp != 0 or w <= 0 or h <= 0:
                fail("header of %s: off=%d dib=%d bpp=%d comp=%d %dx%d" % (src, off, dib, bpp, comp, w, h))
            for k in range(256):
                b, g, rr = head[122 + 4 * k:125 + 4 * k]
                if not (b == g == rr == k):
                    fail("palette of %s not identity at %d" % (src, k))
            stride = (w + 3) & ~3
            if os.path.getsize(src) != off + stride * h:
                fail("source size of %s" % src)
            if r["shape"] != [h, w] or r["value_count"] != w * h or r["sample_size_bytes"] != w * h:
                fail("shape/count mismatch for %s" % r["sample_label"])
            path = os.path.join(data_root, r["sample_path"])
            if os.path.getsize(path) != w * h:
                fail("sample size %s" % path)
            hist = [0] * 256
            hsamp = hashlib.sha256()
            with open(path, "rb") as sp:
                for i in range(h):
                    fh.seek(off + (h - 1 - i) * stride)
                    src_row = fh.read(w)
                    out_row = sp.read(w)
                    if src_row != out_row:
                        fail("pixel mismatch in %s row %d" % (r["sample_label"], i))
                    hsamp.update(out_row)
        with open(path, "rb") as sp:
            pix = sp.read()
        for v in range(256):
            hist[v] = pix.count(bytes((v,)))
        del pix
        n = w * h
        if hsamp.hexdigest() != r["sha256"]:
            fail("sample sha256 mismatch %s" % r["sample_label"])
        present = [v for v in range(256) if hist[v]]
        mean = round(sum(v * c for v, c in enumerate(hist)) / n, 4)
        checks = {"min": present[0], "max": present[-1], "distinct_values": len(present), "mean": mean,
                  "zero_fraction": round(hist[0] / n, 6), "frac_255": round(hist[255] / n, 6)}
        for k, v in checks.items():
            if r[k] != v:
                fail("%s %s: index %r recomputed %r" % (r["sample_label"], k, r[k], v))
        # degeneracy: non-constant, many grey levels, no saturated/zero-dominated frame
        if len(present) < 32 or max(hist) / n > 0.5 or checks["zero_fraction"] > 0.2 or checks["frac_255"] > 0.2:
            fail("degenerate image %s: %s max_bin=%.3f" % (r["sample_label"], checks, max(hist) / n))
        if r["sha256"] in digests:
            fail("duplicate sample content %s" % r["sample_label"])
        digests.add(r["sha256"])
        total += n
        print("ok %s %dx%d mean=%.2f zero=%.6f 255=%.6f distinct=%d" % (
            r["sample_label"], w, h, mean, checks["zero_fraction"], checks["frac_255"], len(present)))
    sc, tb = manifest_totals(manifest)
    if sc != len(rows) or tb != total:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (sc, tb, len(rows), total))
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    set_digest = hashlib.sha256("".join(sorted(digests)).encode()).hexdigest()
    print("verify ok: samples=%d total_size_bytes=%d set_digest=%s" % (len(rows), total, set_digest))


if __name__ == "__main__":
    main()
