#!/usr/bin/env python3
"""Independent verification of the galGal3 consensus-quality uint8 samples.

Re-derives every sample with a different code path than the build (line-by-line
gzip iteration, int() per token, explicit range checks), compares the re-derived
bytes with the sample files by SHA-256, and checks the index, manifest totals,
chromInfo lengths, AGP gap/zero agreement, and non-degeneracy.
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import tomllib

DATASET_ID = "ucsc_galgal3_quals_assembly_consensus_quality_u8"
SERIES_ID = "galgal3_consensus_quality_u8"
KEEP_RE = re.compile(r"^chr([0-9]+|E22C19W28_E50C23|E64)$")
PIN_KEPT = 31
PIN_KEPT_VALUES = 957966592
PIN_ALL = 57
PIN_ALL_VALUES = 1100480441


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--no-pin", action="store_true")
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    quals = os.path.join(dl, "galGal3.quals.fa.gz")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index = os.path.join(root, "index", DATASET_ID, "samples.jsonl")

    sizes = {}
    for line in gzip.open(os.path.join(dl, "chromInfo.txt.gz"), "rt"):
        name, size = line.split("\t")[:2]
        sizes[name] = int(size)
    if not args.no_pin and (len(sizes) != PIN_ALL or sum(sizes.values()) != PIN_ALL_VALUES):
        fail("chromInfo totals changed")
    keep = [n for n in sizes if KEEP_RE.match(n)]
    if not args.no_pin and (len(keep) != PIN_KEPT or sum(sizes[n] for n in keep) != PIN_KEPT_VALUES):
        fail("kept selection does not match the pinned 31 placed autosomes")

    # --- index ---------------------------------------------------------------
    rows = [json.loads(l) for l in open(index)]
    by_rec = {}
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(k) != v:
                fail("index row %s field %s=%r" % (r.get("record"), k, r.get(k)))
        if r["sample_size_bytes"] != r["value_count"]:
            fail("size/value mismatch in index row %s" % r["record"])
        p = os.path.join(root, r["sample_path"])
        if os.path.getsize(p) != r["sample_size_bytes"]:
            fail("file size mismatch %s" % p)
        if r["record"] in by_rec:
            fail("duplicate index record " + r["record"])
        by_rec[r["record"]] = r
    if set(by_rec) != set(keep):
        fail("index records differ from placed-autosome selection")
    on_disk = sorted(f for f in os.listdir(sdir))
    if on_disk != sorted(n + ".bin" for n in keep):
        fail("unexpected files in sample directory: %s" % on_disk)

    # --- manifest totals -------------------------------------------------------
    man = tomllib.load(open(args.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    total = sum(r["sample_size_bytes"] for r in rows)
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes (%d/%d) != realized (%d/%d)"
             % (prim[0]["sample_count"], prim[0]["total_size_bytes"], len(rows), total))
    if total > 1000000000:
        fail("primary output exceeds 1 GB")

    # --- independent re-derivation ------------------------------------------
    counts = {}
    hashes = {}
    hists = {}
    cur = None
    h = None
    hist = None
    n = 0
    pend = bytearray()

    def flush_hist(buf, hh):
        total_before = len(buf)
        counted = 0
        for v in range(100):
            c = buf.count(v)
            hh[v] += c
            counted += c
        if counted != total_before:
            fail("%s: value above 99" % cur)
        del buf[:]

    with gzip.open(quals, "rb") as fh:
        for line in fh:
            if line[:1] == b">":
                if h is not None:
                    flush_hist(pend, hist)
                if cur is not None:
                    counts[cur] = n
                    if h is not None:
                        hashes[cur] = h.hexdigest()
                        hists[cur] = hist
                cur = line[1:].split()[0].decode()
                if cur in counts:
                    fail("duplicate record " + cur)
                n = 0
                if cur in by_rec:
                    h = hashlib.sha256()
                    hist = [0] * 256
                else:
                    h = None
                continue
            toks = line.split()
            n += len(toks)
            if h is not None:
                vals = bytes(map(int, toks))  # ValueError for >255 or negative
                h.update(vals)
                pend += vals
                if len(pend) >= (1 << 22):
                    flush_hist(pend, hist)
            else:
                for t in toks:
                    if not t.isdigit() or int(t) > 99:
                        fail("%s: bad token %r" % (cur, t))
    if h is not None:
        flush_hist(pend, hist)
    if cur is not None:
        counts[cur] = n
        if h is not None:
            hashes[cur] = h.hexdigest()
            hists[cur] = hist
    if set(counts) - set(sizes):
        fail("quals records not in chromInfo: %s" % sorted(set(counts) - set(sizes)))
    absent = set(sizes) - set(counts)
    if absent & set(keep):
        fail("kept records absent from quals: %s" % sorted(absent & set(keep)))
    if not args.no_pin and absent != {"chrUn_random"}:
        fail("records absent from quals %s, expected exactly ['chrUn_random']" % sorted(absent))
    if any(counts[k] != sizes[k] for k in counts):
        fail("record lengths differ from chromInfo")
    if not args.no_pin and (len(counts) != 56 or sum(counts.values()) != 1036609635):
        fail("quals record totals changed")

    agp = {}
    with tarfile.open(os.path.join(dl, "chromAgp.tar.gz"), "r:gz") as tf:
        for m in tf.getmembers():
            base = os.path.basename(m.name)
            if m.isfile() and base.endswith(".agp") and base[:-4] in by_rec:
                gaps = []
                for line in io.TextIOWrapper(tf.extractfile(m), encoding="ascii"):
                    f = line.split("\t")
                    if len(f) > 5 and f[4] in ("N", "U"):
                        gaps.append((int(f[1]) - 1, int(f[2])))
                agp[base[:-4]] = gaps

    g = [0] * 256
    for rec, r in by_rec.items():
        p = os.path.join(root, r["sample_path"])
        fh_hash = hashlib.sha256()
        with open(p, "rb") as fh:
            data = fh.read()
        fh_hash.update(data)
        if fh_hash.hexdigest() != hashes[rec]:
            fail("%s: sample bytes differ from independent re-derivation" % rec)
        if r.get("sha256") != hashes[rec]:
            fail("%s: index sha256 mismatch" % rec)
        hist = hists[rec]
        present = [v for v in range(256) if hist[v]]
        if len(present) < 2:
            fail("%s is constant" % rec)
        if present[0] != r["min"] or present[-1] != r["max"]:
            fail("%s: index min/max mismatch" % rec)
        if max(hist) == len(data):
            fail("%s degenerate" % rec)
        gap_total = 0
        for s, e in agp[rec]:
            if data.count(0, s, e) != e - s:
                fail("%s: AGP gap %d-%d not all zero" % (rec, s + 1, e))
            gap_total += e - s
        if hist[0] < gap_total:
            fail("%s: fewer zeros than gap bases" % rec)
        for v in range(256):
            g[v] += hist[v]
        print("ok %s values=%d distinct=%d zeros=%d gap_bases=%d q97=%.4f q99=%d"
              % (rec, len(data), len(present), hist[0], gap_total, hist[97] / len(data), hist[99]))
        del data

    distinct = sum(1 for c in g if c)
    if distinct < 50:
        fail("global distinct values %d too few" % distinct)
    print("verify_ok samples=%d total_bytes=%d distinct=%d share97=%.4f share0=%.4f share99=%.4f"
          % (len(rows), total, distinct, g[97] / total, g[0] / total, g[99] / total))


if __name__ == "__main__":
    main()
