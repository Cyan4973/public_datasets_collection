#!/usr/bin/env python3
"""Independent verifier for fdic_sod_branch_deposits_kusd_u32.

Re-derives every yearly sample from the downloaded shard JSON with its own
reader (does not import sod.py): a dict keyed by (CERT, BRNUM) per year, same
missing-value policy (null / non-integer / negative / > uint32 DEPSUMBR is
fatal; zeros are kept), sorted by (CERT, BRNUM) and packed with struct '<I'.
Then checks sample bytes, index fields and sha256, the exact 1994..2026 year
set, pinned per-year totals, degeneracy (constant, < 80% single-value fill,
enough distinct values), floors, the 1 GB cap and manifest totals.
"""
import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "fdic_sod_branch_deposits_kusd_u32"
SERIES_ID = "depsumbr_kusd_u32"


def fail(msg):
    sys.exit("VERIFY FAIL: " + msg)


def tsv(path):
    lines = open(path).read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    sd = os.path.join(a.recipe_dir, "scripts")
    totals = {int(r["year"]): int(r["total_rows"]) for r in tsv(os.path.join(sd, "years.tsv"))}
    plan = collections.defaultdict(list)
    for r in tsv(os.path.join(sd, "shards.tsv")):
        plan[int(r["year"])].append((int(r["cert_lo"]), int(r["cert_hi"]), int(r["expected_rows"])))
    years = list(range(1994, 2027))
    if sorted(totals) != years or sorted(plan) != years:
        fail("pinned year set is not 1994..2026")

    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(ln) for ln in open(idx_path) if ln.strip()]
    by_year = {}
    for r in index:
        if r.get("dataset_id") != DATASET_ID or r.get("series_id") != SERIES_ID:
            fail("foreign index row %r" % r)
        for k, v in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                fail("index %s=%r for %s" % (k, r.get(k), r.get("sample_path")))
        by_year[r["survey_year"]] = r
    if sorted(by_year) != years or len(index) != len(years):
        fail("index years %r" % sorted(by_year))

    tot_vals = tot_bytes = 0
    global_counts = collections.Counter()
    sizes = []
    for y in years:
        recs = {}
        for lo, hi, n in plan[y]:
            path = os.path.join(dl, "sod_%d_cert_%d_%d.json" % (y, lo, hi))
            doc = json.load(open(path))
            if doc["meta"]["total"] != n or len(doc["data"]) != n:
                fail("%s count %r/%d != pinned %d" % (path, doc["meta"]["total"], len(doc["data"]), n))
            for item in doc["data"]:
                rec = item["data"]
                c, b, d = rec["CERT"], rec["BRNUM"], rec["DEPSUMBR"]
                for name, v in (("CERT", c), ("BRNUM", b), ("DEPSUMBR", d)):
                    if isinstance(v, bool) or not isinstance(v, int):
                        fail("%d: %s not integer: %r" % (y, name, v))
                if not lo <= c <= hi or b < 0 or d < 0 or d > 0xFFFFFFFF:
                    fail("%d: out-of-range row %r" % (y, rec))
                sid = rec["ID"]
                parts = sid.split("_") if isinstance(sid, str) else []
                if (len(parts) != 3 or not all(p.isdigit() and p.isascii() for p in parts)
                        or tuple(int(p) for p in parts) != (y, c, b)):
                    fail("%d: ID mismatch %r" % (y, rec))
                if (c, b) in recs:
                    fail("%d: duplicate key %r" % (y, (c, b)))
                recs[(c, b)] = d
        if len(recs) != totals[y]:
            fail("%d: %d rows != pinned year total %d" % (y, len(recs), totals[y]))
        vals = [recs[k] for k in sorted(recs)]
        expect = struct.pack("<%dI" % len(vals), *vals)
        r = by_year[y]
        rel = "samples/%s/%s/sod_%d.bin" % (DATASET_ID, SERIES_ID, y)
        if r["sample_path"] != rel:
            fail("%d: sample_path %r" % (y, r["sample_path"]))
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != expect:
            fail("%d: sample bytes differ from independent re-derivation" % y)
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(got):
            fail("%d: index counts" % y)
        if r["sha256"] != hashlib.sha256(got).hexdigest():
            fail("%d: sha256" % y)
        if r["min"] != min(vals) or r["max"] != max(vals):
            fail("%d: min/max" % y)
        cnt = collections.Counter(vals)
        top = cnt.most_common(1)[0]
        if len(cnt) < 2:
            fail("%d: constant sample" % y)
        if top[1] >= 0.8 * len(vals):
            fail("%d: value %d fills %.1f%%" % (y, top[0], 100.0 * top[1] / len(vals)))
        if len(cnt) < 0.3 * len(vals):
            fail("%d: only %d distinct values in %d" % (y, len(cnt), len(vals)))
        gt = sum(1 for v in vals if v > 65535)
        if gt < 0.05 * len(vals):
            fail("%d: only %d values above uint16 range" % (y, gt))
        global_counts.update(cnt)
        tot_vals += len(vals)
        tot_bytes += len(got)
        sizes.append(len(vals))
        print("%d ok values=%d distinct=%d zeros=%d gt65535=%d max=%d"
              % (y, len(vals), len(cnt), cnt.get(0, 0), gt, max(vals)), flush=True)

    sizes.sort()
    if tot_vals < 10000 or sizes[len(sizes) // 2] < 1000:
        fail("floors")
    if tot_bytes > 1_000_000_000:
        fail("1 GB cap")
    man = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    if prim[0]["sample_count"] != len(years) or prim[0]["total_size_bytes"] != tot_bytes:
        fail("manifest totals %r/%r vs realized %d/%d"
             % (prim[0]["sample_count"], prim[0]["total_size_bytes"], len(years), tot_bytes))
    print("verify ok samples=%d values=%d bytes=%d distinct_overall=%d"
          % (len(years), tot_vals, tot_bytes, len(global_counts)))


if __name__ == "__main__":
    main()
