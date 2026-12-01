#!/usr/bin/env python3
"""Independent verifier for ncei_digisonde_au930_16c_channel_amplitude_u8.

Does not import dgs16c.py. Re-reads every pinned .16C download, re-derives
the amplitude stream with a different slicing method (per block, per channel
memoryview slices), re-decodes the LSB preface with integer bit arithmetic,
and compares each emitted sample byte for byte. Also checks index fields,
manifest totals, SHA-256 records, and degeneracy limits.
"""
import argparse
import collections
import hashlib
import json
import os
import sys
import tomllib

BLOCK, NCH, NRG, NBLOCKS = 4096, 16, 128, 190
SIZE = BLOCK * NBLOCKS
NVAL = NBLOCKS * NCH * NRG
SERIES = "au930_16c_channel_amplitude_u8"

errors = []


def err(msg):
    errors.append(msg)
    print("ERROR: " + msg)


def preface_chars(blk):
    # Positions holding preface bits, in order; nibble value = sum(bit_k << k).
    pos = list(range(4, 128)) + list(range(256, 360))
    chars = []
    for i in range(0, len(pos), 4):
        v = 0
        for k in range(4):
            v |= (blk[pos[i + k]] & 1) << k
        chars.append("0123456789ABCDEF"[v])
    return "".join(chars)


def derive(data):
    mv = memoryview(data)
    parts = []
    for b in range(NBLOCKS):
        for c in range(NCH):
            off = b * BLOCK + c * 2 * NRG
            parts.append(mv[off:off + NRG].tobytes())
    return b"".join(parts)


def check_file(data, name):
    if len(data) != SIZE:
        err("%s: size %d" % (name, len(data)))
        return False
    stem = name[len("AU930_"):-len(".16C")]
    yy, ddd = stem[2:4], stem[4:7]
    t_start = int(stem[7:9]) * 3600 + int(stem[9:11]) * 60 + int(stem[11:13])
    prev = -1
    for b in range(NBLOCKS):
        blk = data[b * BLOCK:(b + 1) * BLOCK]
        if blk[0] % 16 != 12:
            err("%s block %d: record type %d" % (name, b, blk[0] % 16))
            return False
        p = preface_chars(blk)
        if p[0:2] != yy or p[2:5] != ddd:
            err("%s block %d: preface date %s" % (name, b, p[0:5]))
            return False
        t = int(p[5:7]) * 3600 + int(p[7:9]) * 60 + int(p[9:11])
        if t < prev or t < t_start or t > t_start + 900:
            err("%s block %d: preface time %s" % (name, b, p[5:11]))
            return False
        prev = t
        if p[18:22] != "%04d" % (10 + b):
            err("%s block %d: preface frequency %s" % (name, b, p[18:22]))
            return False
    return True


def main():
    ap = argparse.ArgumentParser()
    for k in ("manifest", "sources", "downloads", "index", "data-root", "dataset-id"):
        ap.add_argument("--" + k, required=True)
    a = ap.parse_args()

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES:
        err("manifest must have exactly one primary series %s" % SERIES)
    ms = prim[0]

    with open(a.sources, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        src = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    sha_rec = {}
    sha_path = os.path.join(a.downloads, "sha256.tsv")
    if os.path.exists(sha_path):
        for line in open(sha_path, encoding="utf-8"):
            p = line.split()
            if len(p) == 2:
                sha_rec[p[1]] = p[0]
    else:
        err("missing %s" % sha_path)

    rows = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    by_src = {r.get("source_file"): r for r in rows}
    if len(rows) != len(src) or len(by_src) != len(src):
        err("index rows %d != sources %d" % (len(rows), len(src)))
    if len(rows) != ms["sample_count"]:
        err("index rows %d != manifest sample_count %d" % (len(rows), ms["sample_count"]))
    total = sum(r["sample_size_bytes"] for r in rows)
    if total != ms["total_size_bytes"]:
        err("index total %d != manifest total_size_bytes %d" % (total, ms["total_size_bytes"]))

    sample_hashes = set()
    global_hist = collections.Counter()
    max_share = 0.0
    for s in src:
        name = s["filename"]
        dl = os.path.join(a.downloads, s["doy"], name)
        if not os.path.exists(dl):
            err("missing download %s" % dl)
            continue
        data = open(dl, "rb").read()
        h = hashlib.sha256(data).hexdigest()
        if sha_rec.get(name) != h:
            err("%s: sha256 %s != download record %s" % (name, h, sha_rec.get(name)))
        if s.get("sha256", "-") not in ("", "-") and s["sha256"] != h:
            err("%s: sha256 != pinned sources.tsv value" % name)
        if not check_file(data, name):
            continue
        amp = derive(data)
        r = by_src.get(name)
        if r is None:
            err("%s: no index row" % name)
            continue
        expect = {
            "dataset_id": a.dataset_id, "series_id": SERIES, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": NVAL, "value_count": NVAL,
        }
        for k, v in expect.items():
            if r.get(k) != v:
                err("%s: index %s=%r != %r" % (name, k, r.get(k), v))
        sp = os.path.join(a.data_root, r["sample_path"])
        if os.path.isabs(r["sample_path"]) or not r["sample_path"].startswith("samples/%s/%s/" % (a.dataset_id, SERIES)):
            err("%s: bad sample_path %s" % (name, r["sample_path"]))
        if not os.path.exists(sp):
            err("missing sample %s" % sp)
            continue
        got = open(sp, "rb").read()
        if got != amp:
            err("%s: sample bytes differ from re-derived amplitude" % name)
            continue
        hist = collections.Counter(amp)
        low = sum(n for v, n in hist.items() if v < 8)
        if low > NVAL * 1e-4:
            err("%s: %d amplitude codes below 8" % (name, low))
        share = hist.most_common(1)[0][1] / NVAL
        max_share = max(max_share, share)
        if share > 0.5 or len(hist) < 32:
            err("%s: degenerate (mode share %.3f, %d distinct)" % (name, share, len(hist)))
        if r.get("min") != min(hist) or r.get("max") != max(hist) or r.get("distinct") != len(hist):
            err("%s: index min/max/distinct mismatch" % name)
        sample_hashes.add(hashlib.sha256(amp).hexdigest())
        global_hist.update(hist)
    if len(sample_hashes) != len(src):
        err("only %d distinct verified samples of %d sources (duplicates or failures above)"
            % (len(sample_hashes), len(src)))
    # no stray sample files
    sdir = os.path.join(a.data_root, "samples", a.dataset_id, SERIES)
    if os.path.isdir(sdir):
        present = {f for f in os.listdir(sdir) if f.endswith(".u8")}
        indexed = {os.path.basename(r["sample_path"]) for r in rows}
        if present != indexed:
            err("sample dir has %d files, index lists %d" % (len(present), len(indexed)))
    if errors:
        sys.exit("verify FAILED with %d error(s)" % len(errors))
    print("verify ok: %d samples, %d bytes, global distinct=%d, global max=%d, max per-sample mode share=%.3f"
          % (len(rows), total, len(global_hist), max(global_hist), max_share))


if __name__ == "__main__":
    main()
