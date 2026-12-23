#!/usr/bin/env python3
"""Independent verifier for usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16.

Does not import the build helper. For every pinned member it re-inflates the
downloaded raw deflate stream (binascii CRC32), re-walks the SEG-Y structure
with its own offsets, and checks the stored little-endian int16 sample in the
ENCODE direction: each stored value v is re-encoded to its normalized IBM
System/360 single and must equal the source word. Any source word that is not
the normalized encoding is decoded with math.ldexp and must equal v exactly
(so a non-integral or out-of-int16 source value always fails). It then
recomputes index statistics, applies the same degeneracy rules as the build,
checks cross-line trace duplication, and the manifest totals.
"""
import argparse
import array
import binascii
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16"
SERIES_ID = "cdp_stack_amplitude_i16"
NS, DT, STRIDE = 1725, 4000, 240 + 4 * 1725
EXPECT_LINES, EXPECT_TRACES, EXPECT_BYTES = 74, 151167, 521526150


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def ibm_encode_int(v):
    if v == 0:
        return 0
    sign = 0x80000000 if v < 0 else 0
    a = abs(v)
    e = 0
    while 16 ** e <= a:
        e += 1
    return sign | ((64 + e) << 24) | (a * 16 ** (6 - e))


def ibm_decode_float(w):
    frac = w & 0xFFFFFF
    val = math.ldexp(frac, 4 * (((w >> 24) & 0x7F) - 64) - 24)
    return -val if w >> 31 else val


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, recipe = a.data_dir, a.recipe_dir

    manifest = tomllib.loads(open(os.path.join(recipe, "manifest.toml"), encoding="utf-8").read())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest must declare exactly one primary series %s" % SERIES_ID)
    ser = series[0]

    with open(os.path.join(recipe, "members.tsv")) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        members = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in f if l.strip()]
    rows = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    if len(members) != EXPECT_LINES or len(rows) != EXPECT_LINES:
        fail("expected %d members/index rows, got %d/%d" % (EXPECT_LINES, len(members), len(rows)))
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(out_dir) if not x.startswith("."))
    if on_disk != sorted(m["line"] + ".bin" for m in members):
        fail("sample directory contents differ from members.tsv")

    enc = [ibm_encode_int(v) for v in range(-32768, 32768)]
    # spot-check the encoder against the float decoder
    for v in (-32768, -4097, -1, 1, 15, 16, 255, 4096, 32767):
        if ibm_decode_float(enc[v + 32768]) != float(v):
            fail("encoder self-check failed for %d" % v)

    trace_owner = {}
    dup_by_line = collections.Counter()
    tot_traces = tot_bytes = tot_values = 0
    clip_lo = clip_hi = 0
    noncanon_total = 0
    sizes = []
    for m, r in zip(members, rows):
        line = m["line"]
        cs, us, ntr_pin = int(m["compressed_size"]), int(m["uncompressed_size"]), int(m["trace_count"])
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, line + ".bin")
        expect_fields = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "int",
                         "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "line": line,
                         "trace_count": ntr_pin, "value_count": ntr_pin * NS, "sample_size_bytes": ntr_pin * NS * 2,
                         "source_member_crc32": m["crc32"], "shape": [ntr_pin, NS]}
        for k, v in expect_fields.items():
            if r.get(k) != v:
                fail("%s: index field %s=%r, expected %r" % (line, k, r.get(k), v))

        raw = open(os.path.join(root, "downloads", DATASET_ID, "members", line + ".deflate"), "rb").read()
        if len(raw) != cs:
            fail("%s: member size %d != %d" % (line, len(raw), cs))
        src = zlib.decompress(raw, -15)
        if len(src) != us or "%08x" % (binascii.crc32(src) & 0xFFFFFFFF) != m["crc32"]:
            fail("%s: inflated length/CRC mismatch" % line)
        # binary header, SEG-Y rev0 byte positions 3217-3230 (1-based)
        dt = int.from_bytes(src[3216:3218], "big", signed=True)
        ns = int.from_bytes(src[3220:3222], "big", signed=True)
        fmt = int.from_bytes(src[3224:3226], "big", signed=True)
        fold = int.from_bytes(src[3226:3228], "big", signed=True)
        sort = int.from_bytes(src[3228:3230], "big", signed=True)
        if (dt, ns, fmt, fold, sort) != (DT, NS, 1, 120, 4):
            fail("%s: binary header (dt,ns,fmt,fold,sort)=%r" % (line, (dt, ns, fmt, fold, sort)))
        ntr, rem = divmod(len(src) - 3600, STRIDE)
        if rem or ntr != ntr_pin:
            fail("%s: %d traces rem %d, pinned %d" % (line, ntr, rem, ntr_pin))

        blob = open(os.path.join(root, rel), "rb").read()
        if len(blob) != ntr * NS * 2:
            fail("%s: sample has %d bytes, expected %d" % (line, len(blob), ntr * NS * 2))
        if hashlib.sha256(blob).hexdigest() != r.get("sha256"):
            fail("%s: sha256 differs from index" % line)
        vals = array.array("h")
        vals.frombytes(blob)
        if sys.byteorder != "little":
            vals.byteswap()

        noncanon = 0
        zero_traces = 0
        for t in range(ntr):
            o = 3600 + t * STRIDE
            if int.from_bytes(src[o + 114:o + 116], "big") != NS or int.from_bytes(src[o + 116:o + 118], "big", signed=True) != DT:
                fail("%s: trace %d header ns/dt mismatch" % (line, t))
            seg = src[o + 240:o + STRIDE]
            got = vals[t * NS:(t + 1) * NS]
            want = struct.pack(">%dI" % NS, *[enc[v + 32768] for v in got])
            if want != seg:
                words = struct.unpack(">%dI" % NS, seg)
                for j in range(NS):
                    w = words[j]
                    if w != enc[got[j] + 32768]:
                        x = ibm_decode_float(w)
                        if x != float(got[j]) or not x.is_integer():
                            fail("%s: trace %d sample %d source %08x (%r) != stored %d" % (line, t, j, w, x, got[j]))
                        noncanon += 1
            if not any(got):
                zero_traces += 1
            h = hashlib.blake2b(seg, digest_size=16).digest()
            if h in trace_owner:
                dup_by_line[line] += 1
            else:
                trace_owner[h] = line

        n = len(vals)
        st = {"min": min(vals), "max": max(vals), "n_min_clip": vals.count(-32768), "n_max_clip": vals.count(32767),
              "zero_fraction": round(vals.count(0) / n, 6), "zero_traces": zero_traces,
              "distinct_values": len(set(vals)), "noncanonical_words": noncanon}
        for k, v in st.items():
            if r.get(k) != v:
                fail("%s: index %s=%r, recomputed %r" % (line, k, r.get(k), v))
        if st["min"] == st["max"] or st["distinct_values"] < 1000 or st["zero_fraction"] >= 0.2 or zero_traces > ntr // 20:
            fail("%s: degenerate line %r" % (line, st))
        tot_traces += ntr
        tot_bytes += len(blob)
        tot_values += n
        clip_lo += st["n_min_clip"]
        clip_hi += st["n_max_clip"]
        noncanon_total += noncanon
        sizes.append(n)
        print("ok %-12s traces=%5d min=%6d max=%6d clip-=%4d clip+=%4d zero_frac=%.4f zero_traces=%d distinct=%5d noncanon=%d"
              % (line, ntr, st["min"], st["max"], st["n_min_clip"], st["n_max_clip"], st["zero_fraction"], zero_traces,
                 st["distinct_values"], noncanon), flush=True)

    dups = sum(dup_by_line.values())
    worst = max(((dup_by_line[m["line"]] / int(m["trace_count"]), m["line"]) for m in members), default=(0, ""))
    print("duplicate traces (exact payload repeats of an earlier trace, any line): %d; worst line %s %.4f" % (dups, worst[1], worst[0]))
    if worst[0] > 0.01:
        fail("line %s repeats %.2f%% of earlier traces" % (worst[1], 100 * worst[0]))
    if (len(rows), tot_traces, tot_bytes) != (EXPECT_LINES, EXPECT_TRACES, EXPECT_BYTES):
        fail("realized lines/traces/bytes %r differ from expected" % ((len(rows), tot_traces, tot_bytes),))
    if ser.get("sample_count") != len(rows) or ser.get("total_size_bytes") != tot_bytes:
        fail("manifest sample_count/total_size_bytes %r/%r != realized %d/%d"
             % (ser.get("sample_count"), ser.get("total_size_bytes"), len(rows), tot_bytes))
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if tot_values < 10000 or median < 1000:
        fail("below floor")
    print("verify ok: lines=%d traces=%d values=%d bytes=%d median_values=%s clip_-32768=%d clip_+32767=%d noncanonical_words=%d"
          % (len(rows), tot_traces, tot_values, tot_bytes, median, clip_lo, clip_hi, noncanon_total))


if __name__ == "__main__":
    main()
