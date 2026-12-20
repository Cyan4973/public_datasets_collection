#!/usr/bin/env python3
"""Independent verifier for ucsc_goldenpath_2bit_softmask_block_start_u32.

Does NOT import twobit.py. Re-reads the fetched .2bit header/index and record
header ranges with its own struct code, re-derives every chromosome's
maskBlockStarts, and checks:
  - header signature 0x1A412743 (LE), version 0, pinned seqCount, index length
  - main-chromosome selection equals the plan used by build
  - record geometry tiles exactly to the next record offset (or file end)
  - mask blocks: count > 0, sizes > 0, starts strictly ascending, disjoint and
    non-adjacent (start[i] + size[i] < start[i+1]), end <= dnaSize
  - sample bytes equal the re-derived starts byte-for-byte; value_count >= 1000;
    sample not constant; max start > 65535 (uses the upper bytes)
  - per assembly: sha256 of the concatenated starts (index order) equals the
    pinned starts_sha256 in assemblies.tsv
  - index rows: required fields and types; manifest sample_count and
    total_size_bytes; no stray sample files
Missing-value policy (same as build): none; any structural defect is fatal.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "ucsc_goldenpath_2bit_softmask_block_start_u32"
SERIES_ID = "softmask_block_start_u32"
KEEP = re.compile(r"^chr(?:\d+[A-Z]?|\d+[LR]|X|Y|Z|W)$")
REQ = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    sys.stderr.write("VERIFY FAIL: %s\n" % msg)
    sys.exit(1)


def u32(b, off):
    return struct.unpack_from("<I", b, off)[0]


def load_pins(path):
    rows = []
    hdr = None
    for line in open(path):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        cols = line.split("\t")
        if hdr is None:
            hdr = cols
        else:
            rows.append(dict(zip(hdr, cols)))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    pins = load_pins(os.path.join(a.recipe_dir, "scripts", "assemblies.tsv"))

    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQ:
            if k not in r:
                fail("index row missing %s: %s" % (k, r))
        if r["dataset_id"] != DATASET_ID or r["series_id"] != SERIES_ID:
            fail("bad ids in %s" % r["sample_path"])
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("uint", 32, "little", 4):
            fail("bad dtype fields in %s" % r["sample_path"])
        if r["sample_size_bytes"] != 4 * r["value_count"]:
            fail("size/count mismatch in %s" % r["sample_path"])
        if r["sample_path"] in by_path:
            fail("duplicate index row %s" % r["sample_path"])
        by_path[r["sample_path"]] = r

    expected_paths = []
    tot_vals = 0
    tot_bytes = 0
    per_asm = {}
    for p in pins:
        asm = p["assembly"]
        ad = os.path.join(dl, asm)
        hi = open(os.path.join(ad, "header_index.bin"), "rb").read()
        if u32(hi, 0) != 0x1A412743 or u32(hi, 4) != 0 or u32(hi, 12) != 0:
            fail("%s: bad .2bit header" % asm)
        cnt = u32(hi, 8)
        if cnt != int(p["seq_count"]):
            fail("%s: seqCount %d != pinned %s" % (asm, cnt, p["seq_count"]))
        pos = 16
        ents = []
        for _ in range(cnt):
            ln = hi[pos]
            name = hi[pos + 1:pos + 1 + ln].decode("ascii")
            off = u32(hi, pos + 1 + ln)
            ents.append((name, off))
            pos += 5 + ln
        if pos != len(hi) or pos != int(p["index_bytes"]):
            fail("%s: index length %d (file %d, pinned %s)" % (asm, pos, len(hi), p["index_bytes"]))
        offs = sorted(o for _, o in ents)
        if offs[0] != pos:
            fail("%s: first record does not follow index" % asm)
        fsize = int(p["file_size"])
        succ = dict(zip(offs, offs[1:] + [fsize]))
        kept = [(n, o) for n, o in ents if KEEP.match(n)]
        if len(kept) != int(p["kept_chroms"]):
            fail("%s: %d main chromosomes, pinned %s" % (asm, len(kept), p["kept_chroms"]))
        plan = [l.rstrip("\n").split("\t") for l in open(os.path.join(ad, "plan.tsv"))]
        if [(n, o, succ[o]) for n, o in kept] != [(x[0], int(x[1]), int(x[2])) for x in plan]:
            fail("%s: plan.tsv differs from independent selection" % asm)
        asm_vals = 0
        asm_digest = hashlib.sha256()
        for name, off in kept:
            head = open(os.path.join(ad, name + ".head.bin"), "rb").read()
            mask = open(os.path.join(ad, name + ".mask.bin"), "rb").read()
            dna, nb = struct.unpack_from("<II", head, 0)
            if len(head) != 12 + 8 * nb:
                fail("%s %s: head length" % (asm, name))
            m = u32(head, 8 + 8 * nb)
            if m == 0 or len(mask) != 8 * m + 4:
                fail("%s %s: mask count %d / mask bytes %d" % (asm, name, m, len(mask)))
            if u32(mask, 8 * m) != 0:
                fail("%s %s: reserved word non-zero" % (asm, name))
            if off + 16 + 8 * nb + 8 * m + (dna + 3) // 4 != succ[off]:
                fail("%s %s: record does not tile to next offset" % (asm, name))
            starts = struct.unpack_from("<%dI" % m, mask, 0)
            sizes = struct.unpack_from("<%dI" % m, mask, 4 * m)
            # N blocks: in range and ordered
            ns = struct.unpack_from("<%dI" % nb, head, 8) if nb else ()
            nz = struct.unpack_from("<%dI" % nb, head, 8 + 4 * nb) if nb else ()
            pe = -1
            for s, z in zip(ns, nz):
                if z == 0 or s <= pe or s + z > dna:
                    fail("%s %s: bad N block" % (asm, name))
                pe = s + z
            pe = -1
            for s, z in zip(starts, sizes):
                if z == 0 or s <= pe or s + z > dna:
                    fail("%s %s: bad mask block start=%d size=%d prev_end=%d dna=%d"
                         % (asm, name, s, z, pe, dna))
                pe = s + z
            if m < 1000:
                fail("%s %s: only %d values" % (asm, name, m))
            if starts[-1] <= 65535:
                fail("%s %s: max start %d stays in 16-bit range" % (asm, name, starts[-1]))
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, "%s.%s.bin" % (asm, name))
            expected_paths.append(rel)
            r = by_path.get(rel)
            if r is None:
                fail("no index row for %s" % rel)
            data = open(os.path.join(a.data_root, rel), "rb").read()
            if data != mask[:4 * m]:
                fail("%s bytes differ from re-derived maskBlockStarts" % rel)
            if r["value_count"] != m or r["sample_size_bytes"] != len(data):
                fail("%s index counts wrong" % rel)
            if r.get("min") != starts[0] or r.get("max") != starts[-1]:
                fail("%s index min/max wrong" % rel)
            if r.get("sha256") != hashlib.sha256(data).hexdigest():
                fail("%s sha256 wrong" % rel)
            asm_digest.update(data)
            asm_vals += m
            tot_vals += m
            tot_bytes += len(data)
        if asm_vals != int(p["mask_blocks"]):
            fail("%s: %d values != pinned %s" % (asm, asm_vals, p["mask_blocks"]))
        if asm_digest.hexdigest() != p["starts_sha256"]:
            fail("%s: concatenated starts sha256 %s != pinned %s"
                 % (asm, asm_digest.hexdigest(), p["starts_sha256"]))
        per_asm[asm] = asm_vals
        print("verify_asm_ok %s chroms=%d values=%d" % (asm, len(kept), asm_vals))

    if sorted(expected_paths) != sorted(by_path):
        fail("index rows do not match expected samples")
    on_disk = sorted(os.path.join("samples", DATASET_ID, SERIES_ID, f) for f in os.listdir(sdir))
    if on_disk != sorted(expected_paths):
        fail("stray or missing sample files")
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    ser = ser[0]
    if ser["sample_count"] != len(expected_paths) or ser["total_size_bytes"] != tot_bytes:
        fail("manifest totals (%s, %s) != realized (%d, %d)"
             % (ser["sample_count"], ser["total_size_bytes"], len(expected_paths), tot_bytes))
    counts = sorted(by_path[p]["value_count"] for p in expected_paths)
    k = len(counts)
    median = counts[k // 2] if k % 2 else (counts[k // 2 - 1] + counts[k // 2]) / 2
    print("verify_ok samples=%d values=%d bytes=%d median_values=%s min_values=%d"
          % (len(expected_paths), tot_vals, tot_bytes, median, counts[0]))


if __name__ == "__main__":
    main()
