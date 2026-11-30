#!/usr/bin/env python3
"""Independent verifier for nci_ga_wa_radiometric_line_eu_k_f32.

Re-derives every sample from the downloaded .dods responses with its own
parser (struct header parse, array-module byteswap, fill test on decoded
float values), and checks samples, index, manifest totals and the
regime/lattice invariants. Does not import the build modules.
"""
import argparse
import array
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "nci_ga_wa_radiometric_line_eu_k_f32"
SERIES = {"uranium": "wa_airborne_gamma_eu_ppm_f32", "potassium": "wa_airborne_gamma_k_pct_f32"}
FILL = struct.unpack("<f", struct.pack("<f", 9.96921e36))[0]
LICENCE = 'String licence "CC BY 4.0 (C) State of Western Australia (Department of Mines, Industry Regulation and Safety)";'
LATTICE_DECIMALS = 4
LATTICE_MIN_SHARE = 0.999


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def rederive(path, var, points):
    blob = open(path, "rb").read()
    k = blob.index(b"\nData:\n")
    head = blob[:k].decode("ascii")
    decl = re.findall(r"Float32 (\w+)\[point = (\d+)\];", head)
    if decl != [(var, str(points))]:
        fail("%s: DDS declares %r, expected %s[%d]" % (path, decl, var, points))
    n1, n2 = struct.unpack_from(">II", blob, k + 7)
    if (n1, n2) != (points, points) or len(blob) != k + 15 + 4 * points:
        fail("%s: XDR counts/length mismatch" % path)
    a = array.array("f")
    a.frombytes(blob[k + 15:])
    if sys.byteorder == "little":
        a.byteswap()
    kept = array.array("f", (x for x in a if x != FILL))
    if sys.byteorder != "little":
        kept.byteswap()
    return kept.tobytes(), points - len(kept)


def lattice_share(vals, d):
    s = 10 ** d
    hit = 0
    for x in vals:
        if struct.unpack("<f", struct.pack("<f", round(x * s) / s))[0] == x:
            hit += 1
    return hit / len(vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    man = tomllib.load(open(os.path.join(a.recipe, "manifest.toml"), "rb"))
    rows = []
    with open(os.path.join(a.recipe, "files.tsv")) as f:
        head = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(head, l.rstrip("\n").split("\t"))) for l in f if l.strip()]
    if len(rows) != len({r["file"] for r in rows}):
        fail("duplicate files.tsv rows")
    for r in rows:
        if "AWAGS" in r["file"] or int(r["year"]) < 1996 or float(r["k_max"]) > 12 or float(r["k_min"]) >= 0 or float(r["u_min"]) >= 0:
            fail("excluded file pinned: %s" % r["file"])

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    by_path = {e["sample_path"]: e for e in index}
    if len(by_path) != len(index) or len(index) != len(rows) * len(SERIES):
        fail("index has %d rows, expected %d" % (len(index), len(rows) * len(SERIES)))

    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    totals = {}
    for r in rows:
        das = open(os.path.join(dl, "das", r["file"] + ".das"), encoding="utf-8", errors="replace").read()
        if LICENCE not in das:
            fail("%s: licence attribute missing or changed" % r["file"])
        stem = r["file"][:-3]
        for var, series in SERIES.items():
            rel = "samples/%s/%s/%s.bin" % (DATASET_ID, series, stem)
            e = by_path.get(rel)
            if e is None:
                fail("index lacks %s" % rel)
            want, nfill = rederive(os.path.join(dl, "dods", "%s.%s.dods" % (stem, var)), var, int(r["points"]))
            got = open(os.path.join(a.data_root, rel), "rb").read()
            if got != want:
                fail("%s differs from re-derived bytes" % rel)
            n = len(got) // 4
            checks = {"dataset_id": DATASET_ID, "series_id": series, "numeric_kind": "float", "bit_width": 32,
                      "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(got),
                      "value_count": n, "fill_dropped": nfill, "sha256": hashlib.sha256(got).hexdigest(),
                      "source_file": r["file"]}
            for k, v in checks.items():
                if e.get(k) != v:
                    fail("%s index %s=%r expected %r" % (rel, k, e.get(k), v))
            vals = array.array("f")
            vals.frombytes(got)
            if sys.byteorder != "little":
                vals.byteswap()
            lo, hi = min(vals), max(vals)
            if e["min"] != lo or e["max"] != hi:
                fail("%s index min/max mismatch" % rel)
            if any(math.isnan(x) or math.isinf(x) for x in (lo, hi)) or any(x != x for x in vals):
                fail("%s contains NaN/inf" % rel)
            if FILL in (lo, hi) or abs(hi) > 1e6:
                fail("%s contains fill" % rel)
            if not lo < 0:
                fail("%s is clipped (min %r >= 0)" % (rel, lo))
            if var == "potassium" and hi > 12.0:
                fail("%s potassium max %r above concentration cap" % (rel, hi))
            if len(set(vals[: min(n, 200000)])) < 100 or lo == hi:
                fail("%s is degenerate" % rel)
            step = max(1, n // 50000)
            sub = vals[::step]
            share = lattice_share(sub, LATTICE_DECIMALS)
            coarse = lattice_share(sub, LATTICE_DECIMALS - 1)
            if share < LATTICE_MIN_SHARE or coarse > 0.5:
                fail("%s tick lattice: share on 1e-%d %.4f, on 1e-%d %.4f" % (rel, LATTICE_DECIMALS, share, LATTICE_DECIMALS - 1, coarse))
            grid = sorted({round(x * 10 ** LATTICE_DECIMALS) for x in vals})
            gaps = collections.Counter(grid[i + 1] - grid[i] for i in range(len(grid) - 1))
            if any(c > gaps.get(1, 0) for g, c in gaps.items() if g != 1):
                fail("%s count-quantized: modal distinct-value gap is not 1e-%d" % (rel, LATTICE_DECIMALS))
            lin = 0
            prev = None
            for i in range(1, n):
                dcur = vals[i] - vals[i - 1]
                if dcur == prev:
                    lin += 1
                prev = dcur
            lin /= n
            if lin > 0.01:
                fail("%s linear-run share %.4f (interpolated)" % (rel, lin))
            t = totals.setdefault(series, [0, 0, []])
            t[0] += 1
            t[1] += len(got)
            t[2].append(n)
    for s in man["series"]:
        t = totals.get(s["id"])
        if t is None:
            fail("manifest series %s has no samples" % s["id"])
        if s["sample_count"] != t[0] or s["total_size_bytes"] != t[1]:
            fail("manifest %s sample_count/total_size %d/%d != realized %d/%d"
                 % (s["id"], s["sample_count"], s["total_size_bytes"], t[0], t[1]))
        v = sorted(t[2])
        med = v[len(v) // 2]
        if sum(v) < 10000 or med < 1000:
            fail("%s below floor" % s["id"])
        print("series %s samples=%d bytes=%d values=%d median_values=%d min_values=%d"
              % (s["id"], t[0], t[1], sum(v), med, v[0]))
    if set(totals) != {s["id"] for s in man["series"]}:
        fail("series set mismatch")
    print("verify ok")


if __name__ == "__main__":
    main()
