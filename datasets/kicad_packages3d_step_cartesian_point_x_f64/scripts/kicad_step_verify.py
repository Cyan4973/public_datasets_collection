#!/usr/bin/env python3
"""Independent verification for kicad_packages3d_step_cartesian_point_x_f64.

Does not import the build modules. It re-derives the selection and every
sample byte with its own character-level Part 21 scanner and decimal.Decimal
conversion, then checks the index, stored min/max, non-degeneracy, and the
manifest totals.
"""
import argparse
import collections
import decimal
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "kicad_packages3d_step_cartesian_point_x_f64"
MIN_POINTS = 1000
SERIES = {"cartesian_point_x_mm_f64": 0, "cartesian_point_y_mm_f64": 1, "cartesian_point_z_mm_f64": 2}
NUM = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([Ee][+-]?\d+)?$")


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def scan(text):
    """Yield (entity_text_no_ws, ) for every instance in the whole file,
    character by character, honouring '...' strings ('' escape) and /* */."""
    cur = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "'":
            j = i + 1
            while True:
                k = text.index("'", j)
                if k + 1 < n and text[k + 1] == "'":
                    j = k + 2
                    continue
                break
            cur.append(text[i:k + 1])
            i = k + 1
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            i = text.index("*/", i + 2) + 2
        elif c == ";":
            yield "".join(cur)
            cur = []
            i += 1
        elif c in " \t\r\n":
            i += 1
        else:
            cur.append(c)
            i += 1


def header_ok(entities):
    for e in entities:
        if e.startswith("FILE_NAME("):
            return (",('KiCAD','kicad'),('OCCT'),'','KiCAD'," in e)
        if e == "ENDSEC":
            return False
    return False


def model_points(text):
    ents = list(scan(text))
    try:
        d0 = ents.index("DATA")
    except ValueError:
        return None, "no DATA"
    if not header_ok(ents[:d0]):
        return None, "header"
    pts, units = [], []
    for e in ents[d0 + 1:]:
        if "CARTESIAN_POINT" in e:
            if e.count("CARTESIAN_POINT") != 1:
                return None, "complex"
            eq = e.find("=")
            if not (e.startswith("#") and e[1:eq].isdigit() and e[eq + 1:].startswith("CARTESIAN_POINT('")):
                return None, "non-simple"
            body = e[eq + 1 + len("CARTESIAN_POINT("):]
            # skip the name string
            k = 1
            while True:
                k = body.index("'", k)
                if k + 1 < len(body) and body[k + 1] == "'":
                    k += 2
                    continue
                break
            rest = body[k + 1:]
            if not (rest.startswith(",(") and rest.endswith("))")):
                return None, "shape"
            toks = rest[2:-2].split(",")
            if len(toks) != 3 or not all(NUM.match(t) for t in toks):
                return None, "coords"
            vals = tuple(float(decimal.Decimal(t)) for t in toks)
            if not all(math.isfinite(v) for v in vals):
                return None, "nonfinite"
            pts.append(vals)
        if "LENGTH_UNIT()" in e:
            units.append(e)
    if not units or any("SI_UNIT(.MILLI.,.METRE.)" not in u for u in units):
        return None, "unit"
    return pts, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    by_key = {(r["series_id"], r["source_path"]): r for r in index}
    if len(by_key) != len(index):
        fail("duplicate index rows")

    pinned = []
    with open(os.path.join(a.recipe_dir, "scripts", "eligible_step_files.tsv")) as fh:
        next(fh)
        for line in fh:
            p, oid, size = line.rstrip("\n").split("\t")
            pinned.append((p, oid, int(size)))
    pinned.sort()

    seen = set()
    seen_series = {sid: set() for sid in SERIES}
    expected_rows = {sid: set() for sid in SERIES}
    series_dups = collections.Counter()
    expected = []
    reasons = collections.Counter()
    for p, oid, size in pinned:
        f = os.path.join(root, "downloads", DATASET_ID, "step", p)
        raw = open(f, "rb").read()
        if len(raw) != size:
            fail(f"size mismatch {p}")
        pts, why = model_points(raw.decode("latin-1"))
        if pts is None:
            reasons[why] += 1
            continue
        if len(pts) < MIN_POINTS:
            reasons["below_min_points"] += 1
            continue
        h = hashlib.sha256(b"".join(struct.pack("<3d", *q) for q in pts)).digest()
        if h in seen:
            reasons["duplicate"] += 1
            continue
        seen.add(h)
        expected.append(p)
        for sid, axis in SERIES.items():
            vals = [q[axis] for q in pts]
            want = struct.pack(f"<{len(vals)}d", *vals)
            sh = hashlib.sha256(want).digest()
            if sh in seen_series[sid]:
                series_dups[sid] += 1
                if (sid, p) in by_key:
                    fail(f"series-duplicate sample was written {sid} {p}")
                continue
            seen_series[sid].add(sh)
            expected_rows[sid].add(p)
            r = by_key.get((sid, p))
            if r is None:
                fail(f"missing index row {sid} {p}")
            got = open(os.path.join(root, r["sample_path"]), "rb").read()
            if got != want:
                fail(f"sample bytes differ {r['sample_path']}")
            exp = {"dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64,
                   "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                   "sample_size_bytes": len(want), "value_count": len(vals),
                   "min": min(vals), "max": max(vals), "source_blob_oid": oid}
            for k, v in exp.items():
                if r.get(k) != v:
                    fail(f"index field {k}={r.get(k)!r} != {v!r} for {r['sample_path']}")
            if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{sid}/"):
                fail(f"bad sample_path {r['sample_path']}")
            if len(set(vals)) < 2:
                fail(f"constant sample {r['sample_path']}")
    for sid in SERIES:
        got_rows = {r["source_path"] for r in index if r["series_id"] == sid}
        if got_rows != expected_rows[sid]:
            fail(f"{sid}: index rows {len(got_rows)} != expected {len(expected_rows[sid])}")
    if len(index) != sum(len(v) for v in expected_rows.values()):
        fail("index has rows outside the expected per-series sets")

    on_disk = set()
    for sid in SERIES:
        d = os.path.join(root, "samples", DATASET_ID, sid)
        on_disk |= {f"samples/{DATASET_ID}/{sid}/{x}" for x in os.listdir(d)}
    if on_disk != {r["sample_path"] for r in index}:
        fail("sample files on disk do not match the index")

    # Series-level degeneracy checks and manifest totals.
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES:
        rs = [r for r in index if r["series_id"] == sid]
        cnt = collections.Counter()
        total_vals = 0
        digests = set()
        for r in rs:
            b = open(os.path.join(root, r["sample_path"]), "rb").read()
            dg = hashlib.sha256(b).digest()
            if dg in digests:
                fail(f"{sid}: byte-identical samples ({r['sample_path']})")
            digests.add(dg)
            v = struct.unpack(f"<{len(b) // 8}d", b)
            cnt.update(v)
            total_vals += len(v)
        top = cnt.most_common(1)[0][1] / total_vals
        if top >= 0.8:
            fail(f"{sid}: one value holds {top:.1%} of the series")
        if len(cnt) < 1000:
            fail(f"{sid}: only {len(cnt)} distinct values")
        m = mseries[sid]
        tb = sum(r["sample_size_bytes"] for r in rs)
        if m["sample_count"] != len(rs) or m["total_size_bytes"] != tb:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} != {len(rs)}/{tb}")
        med = sorted(r["value_count"] for r in rs)[len(rs) // 2]
        print(f"{sid}: samples={len(rs)} values={total_vals} bytes={tb} median_values={med} "
              f"distinct={len(cnt)} top_value_share={top:.4f}")
    print(f"verified kept_models={len(expected)} skipped={dict(reasons)} series_duplicates={dict(series_dups)}")


if __name__ == "__main__":
    main()
