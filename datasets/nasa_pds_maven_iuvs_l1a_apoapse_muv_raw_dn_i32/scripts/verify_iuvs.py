#!/usr/bin/env python3
"""Independent re-derivation of every MAVEN IUVS L1A apoapse MUV sample.

Does not import iuvs_l1a.py: it has its own FITS card reader, its own regime
pins, and uses struct ('>i' -> '<i') instead of array.byteswap.  Checks:
  * each inventory product either produced a sample or is listed as withheld
    with a re-derived reason (BLANK/negative/degenerate), and nothing else;
  * sample bytes equal the re-decoded primary HDU, little-endian, native
    [integration][spatial][spectral] order;
  * index rows: required fields, sizes, min/max/median/distinct recomputed
    from the stored int32 values, SHA-256s;
  * no stray files; manifest sample_count / total_size_bytes match;
  * no constant or degenerate sample (>= 1000 values, >= 256 distinct,
    no single value covering more than 50% of a cube)."""
import argparse
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32"
SERIES_ID = "iuvs_apoapse_muv_raw_dn_i32"
PINS = {"BITPIX": "32", "NAXIS": "3", "NAXIS1": "15", "NAXIS2": "133", "XUV": "MUV",
        "BIN_TBL": "LINEAR 0,18 linear_0074", "N_FILL": "0", "BLANK": "-1",
        "SPA_OFS": "103", "SPA_SIZE": "6", "SPE_OFS": "206", "SPE_SIZE": "34"}
FPINS = {"INT_TIME": 0.4, "MCP_VOLT": 595.482}
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def cards_of(buf):
    out = {}
    for off in range(0, len(buf), 80):
        rec = buf[off:off + 80].decode("ascii")
        if rec.startswith("END     ") or rec.rstrip() == "END":
            return out, (off // 2880 + 1) * 2880
        if rec[8:10] != "= ":
            continue
        body = rec[10:].strip()
        if body.startswith("'"):
            val = body[1:body.index("'", 1)].strip()
        else:
            val = body.split("/", 1)[0].strip()
        out[rec[:8].strip()] = val
    fail("no END card")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--inventory")
    a = ap.parse_args()
    inv = a.inventory or os.path.join(a.recipe, "files.tsv")
    root = a.data_root
    lines = open(inv).read().splitlines()
    head = lines[0].split("\t")
    products = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for l in open(idx_path):
        rec = json.loads(l)
        for k in REQUIRED:
            if k not in rec:
                fail("index row lacks %s" % k)
        stem = os.path.basename(rec["sample_path"])[:-4]
        if stem in index:
            fail("duplicate index row %s" % stem)
        index[stem] = rec
    stats_path = os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")
    withheld = {w["stem"] for w in json.load(open(stats_path))["withheld"]}
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(sample_dir))
    seen = set()
    total_bytes = total_vals = 0
    for p in products:
        stem = p["stem"]
        slice_path = os.path.join(root, "downloads", DATASET_ID, "slices", stem + ".primary.bin")
        buf = open(slice_path, "rb").read()
        cards, hb = cards_of(buf)
        if hb != int(p["header_bytes"]) or len(buf) != int(p["slice_bytes"]):
            fail("%s header/slice size mismatch" % stem)
        for k, v in PINS.items():
            if cards.get(k) != v:
                fail("%s card %s=%r" % (stem, k, cards.get(k)))
        for k, v in FPINS.items():
            if abs(float(cards[k]) - v) > 5e-4:
                fail("%s card %s=%r" % (stem, k, cards[k]))
        n3 = int(cards["NAXIS3"])
        if n3 != int(p["naxis3"]) or n3 < 20:
            fail("%s NAXIS3 %d" % (stem, n3))
        n = 15 * 133 * n3
        vals = struct.unpack(">%di" % n, buf[hb:hb + 4 * n])
        counts = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values())
        reasons = []
        if -1 in counts:
            reasons.append("blank")
        if min(vals) < 0:
            reasons.append("negative")
        if len(counts) < 256 or top > 0.5 * n:
            reasons.append("degenerate")
        if reasons:
            if stem not in withheld or stem in index:
                fail("%s should be withheld (%s)" % (stem, reasons))
            continue
        if stem in withheld or stem not in index:
            fail("%s missing from index or wrongly withheld" % stem)
        rec = index[stem]
        want = struct.pack("<%di" % n, *vals)
        name = stem + ".i32"
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        if rec["sample_path"] != rel:
            fail("%s sample_path %s" % (stem, rec["sample_path"]))
        got = open(os.path.join(root, rel), "rb").read()
        if got != want:
            fail("%s sample bytes differ from re-derived primary HDU" % stem)
        stored = struct.unpack("<%di" % n, got)
        srt = sorted(stored)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * n,
            "value_count": n, "min": srt[0], "max": srt[-1], "median": srt[n // 2],
            "distinct_values": len(counts), "shape": [n3, 133, 15],
            "values_above_65535": sum(1 for v in stored if v > 65535),
            "sample_sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, v in checks.items():
            if rec.get(k) != v:
                fail("%s index %s=%r, re-derived %r" % (stem, k, rec.get(k), v))
        if n < 1000 or srt[0] == srt[-1]:
            fail("%s degenerate" % stem)
        seen.add(name)
        total_bytes += len(got)
        total_vals += n
    if on_disk != seen:
        fail("stray or missing sample files: %s" % sorted(on_disk ^ seen)[:5])
    if set(index) - {s[:-4] for s in seen}:
        fail("index rows without products")
    if len(withheld) > 0.1 * len(products):
        fail("too many withheld products: %d" % len(withheld))
    man = open(os.path.join(a.recipe, "manifest.toml")).read()
    sc = re.findall(r"^sample_count\s*=\s*(\d+)", man, re.M)
    tb = re.findall(r"^total_size_bytes\s*=\s*(\d+)", man, re.M)
    if sc != [str(len(seen))] or tb != [str(total_bytes)]:
        fail("manifest totals %s/%s != realized %d/%d" % (sc, tb, len(seen), total_bytes))
    print("verify ok: %d samples, %d values, %d bytes, %d withheld" % (len(seen), total_vals, total_bytes, len(withheld)))


if __name__ == "__main__":
    main()
