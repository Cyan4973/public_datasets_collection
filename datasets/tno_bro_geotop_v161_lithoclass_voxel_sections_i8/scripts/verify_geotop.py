#!/usr/bin/env python3
"""Independent verification of the GeoTOP int8 vertical sections.

Re-decodes every downloaded DAP4 plane, re-derives the per-plane y span from
the kans_5 plane (build derives it from lithok; both fill masks must agree),
re-slices the dataset-wide z crop, and byte-compares every emitted sample.
Also checks value domains, fill policy, non-degeneracy, index fields, plane
coverage, and manifest sample_count / total_size_bytes.
"""
import argparse
import json
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dap4  # noqa: E402

DATASET_ID = "tno_bro_geotop_v161_lithoclass_voxel_sections_i8"
NY, NZ, ZK, FILL = 2811, 313, 300, -127
XS = list(range(0, 2646, 25))
SERIES = {
    "geotop_lithok_most_probable_lithoclass_i8": ("lithok", set(range(10))),
    "geotop_kans5_fine_sand_probability_pct_i8": ("kans_5", set(range(101))),
}


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def load(path, var):
    dmr, name, dims, vb, n = dap4.decode(open(path, "rb").read())
    if name != var or dims != [1, NY, NZ]:
        fail(f"{path}: {name} {dims}")
    if "geotop v01r6s1" not in dmr or "GeoTOP 1.6.1" not in dmr:
        fail(f"{path}: model version attributes missing")
    return struct.unpack("<%dh" % n, vb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    man = tomllib.load(open(a.manifest, "rb"))
    if man.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id")
    mser = {s["id"]: s for s in man["series"]}
    if set(mser) != set(SERIES):
        fail(f"manifest series {sorted(mser)}")
    rows = [json.loads(l) for l in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) if l.strip()]
    by = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["element_size_bytes"], r["endianness"]) != \
                (DATASET_ID, "int", 8, 1, "little"):
            fail(f"index row type fields {r['sample_path']}")
        if r["series_id"] not in SERIES:
            fail(f"unknown series {r['series_id']}")
        key = (r["series_id"], r["x_index"])
        if key in by:
            fail(f"duplicate row {key}")
        by[key] = r
    xs_emitted = {}
    for sid in SERIES:
        xs_emitted[sid] = sorted(x for s, x in by if s == sid)
    lk_x, k5_x = (xs_emitted[s] for s in SERIES)
    if lk_x != k5_x:
        fail("series cover different planes")
    if not set(lk_x) <= set(XS):
        fail("unexpected x index")
    dl = os.path.join(root, "downloads", DATASET_ID, "planes")
    totals = {sid: [0, 0, 0, set()] for sid in SERIES}  # values, bytes, fill, distinct
    for xi in XS:
        lk = load(os.path.join(dl, f"lithok_x{xi:04d}.dap"), "lithok")
        k5 = load(os.path.join(dl, f"kans_5_x{xi:04d}.dap"), "kans_5")
        # y span from kans_5 (independent of build's lithok-based derivation)
        cols = [y for y in range(NY) if any(v != FILL for v in k5[y * NZ:(y + 1) * NZ])]
        if not cols:
            if xi in lk_x:
                fail(f"x={xi}: all-fill plane emitted")
            if any(v != FILL for v in lk):
                fail(f"x={xi}: lithok has data where kans_5 has none")
            print(f"x={xi}: no modelled voxel, skipped")
            continue
        if xi not in lk_x:
            fail(f"x={xi}: plane with modelled voxels not emitted")
        y0, y1 = cols[0], cols[-1]
        for y in range(NY):
            for z in range(NZ):
                i = y * NZ + z
                a_, b_ = lk[i], k5[i]
                if (a_ == FILL) != (b_ == FILL):
                    fail(f"x={xi} y={y} z={z}: fill masks differ")
                if a_ != FILL and (z >= ZK or y < y0 or y > y1):
                    fail(f"x={xi} y={y} z={z}: modelled voxel outside emitted crop")
        for sid, (var, dom) in SERIES.items():
            r = by[(sid, xi)]
            src = lk if var == "lithok" else k5
            exp = bytearray()
            for y in range(y0, y1 + 1):
                exp += struct.pack("%db" % ZK, *src[y * NZ:y * NZ + ZK])
            path = os.path.join(root, r["sample_path"])
            got = open(path, "rb").read()
            if got != bytes(exp):
                fail(f"{r['sample_path']}: bytes differ from re-derived plane")
            n = len(got)
            if r["value_count"] != n or r["sample_size_bytes"] != n or n != (y1 - y0 + 1) * ZK:
                fail(f"{r['sample_path']}: size/value_count mismatch")
            if r.get("y_index_start") != y0 or r.get("y_count") != y1 - y0 + 1 or r.get("z_count") != ZK:
                fail(f"{r['sample_path']}: geometry fields mismatch")
            vals = struct.unpack("%db" % n, got)
            ds = set(vals)
            if not (ds - {FILL}) <= dom:
                fail(f"{r['sample_path']}: values outside domain {sorted(ds - {FILL} - dom)}")
            if len(ds) < 2:
                fail(f"{r['sample_path']}: constant sample")
            if r.get("min") != min(vals) or r.get("max") != max(vals):
                fail(f"{r['sample_path']}: min/max mismatch")
            t = totals[sid]
            t[0] += n
            t[1] += n
            t[2] += vals.count(FILL)
            t[3] |= ds
        print(f"x={xi} ok y={y0}..{y1}", flush=True)
    for sid, t in totals.items():
        ms = mser[sid]
        cnt = len(xs_emitted[sid])
        if ms.get("sample_count") != cnt or ms.get("total_size_bytes") != t[1]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} "
                 f"!= realized {cnt}/{t[1]}")
        if len(t[3] - {FILL}) < 3:
            fail(f"{sid}: degenerate value set {sorted(t[3])}")
        print(f"{sid}: samples={cnt} values={t[0]} bytes={t[1]} fill_fraction={t[2] / t[0]:.4f} "
              f"distinct_nonfill={len(t[3] - {FILL})}")
    if len(rows) != sum(len(v) for v in xs_emitted.values()):
        fail("row count")
    print("verify ok")


if __name__ == "__main__":
    main()
