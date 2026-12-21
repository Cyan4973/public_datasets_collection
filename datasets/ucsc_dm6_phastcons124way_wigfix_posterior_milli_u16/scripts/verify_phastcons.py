#!/usr/bin/env python3
"""Independent verifier for ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16.

Shares no code with wigfix_phastcons.py. It re-reads every wigFix.gz with a
different decoding path (raw zlib member streaming instead of the gzip module,
a split-based header parser, and float-based conversion round(float(tok)*1000)
confirmed by re-formatting the integer back to the exact 3-decimal source
text). It re-derives the section list and the >=1000-base policy, compares
every sample file byte for byte, checks every index field, stray files and the
manifest totals, and rejects degenerate output (constant samples above 1% of
samples, fewer than 900 distinct values, a pooled mode share >= 50%).
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16"
SERIES_ID = "phastcons124way_posterior_milli_u16"
CHROMS = ("chr2L", "chr2R", "chr3L", "chr3R", "chr4", "chrX", "chrY")
MIN_BASES = 1000
TOP = 1000


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def gunzip_lines(path):
    """Stream decompressed lines (multi-member aware) without the gzip module."""
    pending = b""
    members = 0
    with open(path, "rb") as fh:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        fed = False
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            while chunk:
                fed = True
                out = d.decompress(chunk)
                if out:
                    parts = (pending + out).split(b"\n")
                    pending = parts.pop()
                    yield from parts
                if d.eof:
                    members += 1
                    chunk = d.unused_data
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    fed = False
                else:
                    chunk = b""
        if fed or members == 0:
            fail("%s: truncated or empty gzip stream" % path)
    if pending:
        fail("%s: no trailing newline" % path)


def token_to_milli(tok, memo):
    v = memo.get(tok)
    if v is not None:
        return v
    s = tok.decode("ascii")
    try:
        f = float(s)
    except ValueError:
        fail("non-numeric token %r" % s)
    v = int(round(f * 1000.0))
    if not (0 <= v <= TOP):
        fail("token %r outside [0.000, 1.000]" % s)
    if s != "%d.%03d" % (v // 1000, v % 1000):
        fail("token %r does not round-trip to the exact 3-decimal text" % s)
    memo[tok] = v
    return v


def sections_of(path, chrom):
    memo = {}
    vals = None
    start = None
    prev_end = 1
    for ln in gunzip_lines(path):
        v = memo.get(ln)
        if v is not None:
            vals.append(v)
            continue
        if ln[:1] == b"f":
            parts = ln.split(b" ")
            if parts[0] != b"fixedStep":
                fail("%s: unexpected line %r" % (path, ln[:80]))
            kv = {}
            for p in parts[1:]:
                k, _, val = p.partition(b"=")
                kv[k.decode()] = val.decode()
            if set(kv) - {"chrom", "start", "step", "span"} or kv.get("chrom") != chrom:
                fail("%s: bad header %r" % (path, ln))
            if kv.get("step") != "1" or kv.get("span", "1") != "1":
                fail("%s: step/span not 1 in %r" % (path, ln))
            if vals is not None:
                if not vals:
                    fail("%s: empty section at %d" % (path, start))
                yield start, vals
                prev_end = start + len(vals)
            start = int(kv["start"])
            if start < prev_end:
                fail("%s: overlapping section at %d" % (path, start))
            vals = []
        else:
            if vals is None:
                fail("%s: data before header" % path)
            vals.append(token_to_milli(ln, memo))
    if not vals:
        fail("%s: no data / empty last section" % path)
    yield start, vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--chroms", help="comma list (testing only)")
    ap.add_argument("--skip-manifest-totals", action="store_true", help="testing only")
    a = ap.parse_args()
    global CHROMS
    if a.chroms:
        CHROMS = tuple(a.chroms.split(","))
    root = a.data_root
    man = tomllib.load(open(a.manifest, "rb"))
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id mismatch")
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("expected exactly one primary series %s" % SERIES_ID)
    ser = prim[0]
    if ser.get("numeric_kind") != "uint" or ser.get("bit_width") != 16:
        fail("manifest series must be uint16")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    by_path = {}
    for r in rows:
        if r["sample_path"] in by_path:
            fail("duplicate index path %s" % r["sample_path"])
        by_path[r["sample_path"]] = r

    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.path.relpath(os.path.join(sample_dir, f), root) for f in os.listdir(sample_dir))
    stray_top = set(os.listdir(os.path.join(root, "samples", DATASET_ID))) - {SERIES_ID}
    if stray_top:
        fail("stray entries in samples dir: %s" % sorted(stray_top))

    expected = []
    total_hist = collections.Counter()
    dropped_secs = dropped_bases = 0
    constant = 0
    high_fill = []
    for chrom in CHROMS:
        gz = os.path.join(root, "downloads", DATASET_ID, "%s.phastCons124way.wigFix.gz" % chrom)
        n_kept = 0
        for start1, vals in sections_of(gz, chrom):
            if len(vals) < MIN_BASES:
                dropped_secs += 1
                dropped_bases += len(vals)
                continue
            n_kept += 1
            start0 = start1 - 1
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, "%s_%d_%d.bin" % (chrom, start0, start0 + len(vals)))
            expected.append(rel)
            r = by_path.get(rel)
            if r is None:
                fail("missing index row for %s" % rel)
            blob = struct.pack("<%dH" % len(vals), *vals)
            with open(os.path.join(root, rel), "rb") as fh:
                got = fh.read()
            if got != blob:
                fail("byte mismatch in %s" % rel)
            c = collections.Counter(vals)
            if len(c) < 2:
                constant += 1
            mv, mc = c.most_common(1)[0]
            if mc / len(vals) >= 0.8:
                high_fill.append("%s:%d mode=%d share=%.4f n=%d" % (chrom, start0, mv, mc / len(vals), len(vals)))
            want = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(blob), "value_count": len(vals), "chrom": chrom,
                "chrom_start_0based": start0, "chrom_end_0based_exclusive": start0 + len(vals),
                "wigfix_start_1based": start1, "min": min(vals), "max": max(vals),
                "distinct_values": len(c), "mode_count": mc,
                "count_eq_0": c.get(0, 0), "count_eq_1000": c.get(TOP, 0),
                "count_gt_255": sum(n for k, n in c.items() if k > 255),
                "sha256": hashlib.sha256(blob).hexdigest(),
            }
            for k, v in want.items():
                if r.get(k) != v:
                    fail("index field %s of %s: %r != %r" % (k, rel, r.get(k), v))
            if c.get(r.get("mode_value"), -1) != mc:
                fail("index mode_value of %s is not a most-common value" % rel)
            total_hist.update(c)
        if n_kept == 0:
            fail("%s yielded no samples" % chrom)
        print("verified chrom=%s samples=%d" % (chrom, n_kept), flush=True)

    if set(expected) != set(by_path):
        fail("index rows differ from re-derived samples (%d vs %d)" % (len(by_path), len(expected)))
    if on_disk != set(expected):
        fail("sample files on disk differ from re-derived set: extra=%s missing=%s"
             % (sorted(on_disk - set(expected))[:5], sorted(set(expected) - on_disk)[:5]))
    order = [r["sample_path"] for r in rows]
    if order != expected:
        fail("index order is not chromosome/genomic order")

    n_vals = sum(total_hist.values())
    n_bytes = 2 * n_vals
    if not a.skip_manifest_totals and (ser["sample_count"] != len(expected) or ser["total_size_bytes"] != n_bytes):
        fail("manifest totals (%d samples, %d bytes) != realized (%d, %d)"
             % (ser["sample_count"], ser["total_size_bytes"], len(expected), n_bytes))
    mode_v, mode_c = total_hist.most_common(1)[0]
    if mode_c / n_vals >= 0.5:
        fail("dominant value %d share %.3f" % (mode_v, mode_c / n_vals))
    if len(total_hist) < 900:
        fail("only %d distinct values" % len(total_hist))
    if max(total_hist) > TOP:
        fail("value above 1000")
    if constant > 0.01 * len(expected):
        fail("%d constant samples of %d" % (constant, len(expected)))
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if n_vals < 10000 or median < 1000:
        fail("below floor (values=%d median=%s)" % (n_vals, median))
    print(json.dumps({
        "verified_samples": len(expected), "values": n_vals, "bytes": n_bytes,
        "median_values": median, "min_values": sizes[0], "max_values": sizes[-1],
        "distinct": len(total_hist), "max_value": max(total_hist),
        "mode_value": mode_v, "mode_share": round(mode_c / n_vals, 5),
        "share_eq_0": round(total_hist.get(0, 0) / n_vals, 5),
        "share_eq_1000": round(total_hist.get(TOP, 0) / n_vals, 5),
        "share_gt_255": round(sum(n for k, n in total_hist.items() if k > 255) / n_vals, 5),
        "constant_samples": constant, "samples_mode_share_ge_0_8": high_fill,
        "dropped_short_sections": dropped_secs, "dropped_short_bases": dropped_bases,
    }, sort_keys=True))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
