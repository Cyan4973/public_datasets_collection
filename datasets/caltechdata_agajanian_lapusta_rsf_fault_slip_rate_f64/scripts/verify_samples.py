"""Independent verification of the vdat slip-rate samples.

Does not import mat5z/zipcd/build code. Re-checks each extracted MAT member
against the pinned size and CRC-32, decodes it with its own MAT v5 walker
(miCOMPRESSED -> miMATRIX, small-element tags), finds the variable 'vdat' by
name, byte-compares the sample, recomputes every index statistic from the
stored float64 values, rejects non-finite / non-positive / constant /
degenerate samples, and checks manifest totals.

Usage: verify_samples.py <selection.tsv> <mat_dir> <index.jsonl> <manifest.toml>
                         <data_root> <dataset_id> <series_id>
"""
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

REQ = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
       "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]
MODE_LIMIT = 0.80        # one repeated value (the 1e-9 plate rate) must stay below this
DISTINCT_MIN = 0.10      # distinct-value fraction floor per sample
SNAPSHOT_VARIATION_MIN = 0.5  # at least half the snapshots must vary along the line
# Quasi-dynamic case: station 3 mirrors station 2 (no symmetry breaking), so it is
# downloaded but not emitted. Kept in sync with build_samples.py by the file-set check.
EXCLUDED = {("dynamics", "qd", "3")}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def sub(buf, pos):
    word, n = struct.unpack_from("<II", buf, pos)
    if word & 0xFFFF0000:
        return word & 0xFFFF, word >> 16, pos + 4, pos + 8
    return word, n, pos + 8, pos + 8 + (-(-n // 8)) * 8


def find_var(mat, want):
    if mat[:19] != b"MATLAB 5.0 MAT-file" or mat[126:128] != b"IM":
        fail("bad MAT v5 header")
    pos, hits = 128, []
    while pos < len(mat):
        t, n = struct.unpack_from("<II", mat, pos)
        if t == 15:
            elem = zlib.decompress(mat[pos + 8:pos + 8 + n])
            pos += 8 + n
        elif t == 14:
            elem = mat[pos:pos + 8 + n]
            pos += 8 + (-(-n // 8)) * 8
        else:
            fail(f"top-level element type {t}")
        mt, mn, p, _ = sub(elem, 0)
        if mt != 14:
            fail("compressed element is not a matrix")
        _ft, _fn, fp, p = sub(elem, p)
        flags = struct.unpack_from("<I", elem, fp)[0]
        _dt, dn, dp, p = sub(elem, p)
        dims = list(struct.unpack_from(f"<{dn // 4}i", elem, dp))
        _nt, nn, npos, p = sub(elem, p)
        name = elem[npos:npos + nn].decode("latin-1")
        if name == want:
            rt, rn, rp, _ = sub(elem, p)
            hits.append((flags, dims, rt, elem[rp:rp + rn]))
    if pos != len(mat):
        fail("MAT element chain does not end at file end")
    if len(hits) != 1:
        fail(f"variable {want!r} found {len(hits)} times")
    return hits[0]


def main():
    sel_path, mat_dir, index_path, manifest_path, data_root, dataset_id, series_id = sys.argv[1:8]
    lines = [ln.rstrip("\n").split("\t") for ln in open(sel_path) if ln.strip() and not ln.startswith("#")]
    sel = [dict(zip(lines[0], ln)) for ln in lines[1:]]
    if len(sel) != 39:
        fail(f"selection rows {len(sel)} != 39")
    sel = [r for r in sel if (r["group"], r["case"], r["station"]) not in EXCLUDED]
    if len(sel) != 38:
        fail(f"emitted selection rows {len(sel)} != 38")
    idx = [json.loads(ln) for ln in open(index_path) if ln.strip()]
    if len(idx) != len(sel):
        fail(f"index rows {len(idx)} != selection rows {len(sel)}")
    sample_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    on_disk = sorted(os.listdir(sample_dir))
    expect = sorted(f"{r['group']}__{r['case']}__stn{r['station']}.f64" for r in sel)
    if on_disk != expect:
        fail(f"sample files on disk differ from selection: {set(on_disk) ^ set(expect)}")
    total_vals = total_bytes = 0
    for r, row in zip(sel, idx):
        stem = f"{r['group']}__{r['case']}__stn{r['station']}"
        for k in REQ:
            if k not in row:
                fail(f"{stem}: index missing {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (dataset_id, series_id, "float", 64, "little", 8, "ieee754"):
            fail(f"{stem}: index type fields wrong")
        if row["sample_path"] != f"samples/{dataset_id}/{series_id}/{stem}.f64":
            fail(f"{stem}: sample_path {row['sample_path']}")
        mat = open(os.path.join(mat_dir, stem + ".mat"), "rb").read()
        if len(mat) != int(r["usize"]) or zlib.crc32(mat) & 0xFFFFFFFF != int(r["crc32"]):
            fail(f"{stem}: MAT size/CRC-32 mismatch")
        flags, dims, rt, data = find_var(mat, "vdat")
        nrow, ncol = int(r["vdat_rows"]), int(r["vdat_cols"])
        if flags & 0xFF != 6 or flags & 0x800 or rt != 9:
            fail(f"{stem}: vdat is not a real miDOUBLE double array")
        if dims != [nrow, ncol] or len(data) != nrow * ncol * 8:
            fail(f"{stem}: vdat dims {dims} / bytes {len(data)}")
        sample = open(os.path.join(data_root, row["sample_path"]), "rb").read()
        if sample != data:
            fail(f"{stem}: sample bytes differ from re-derived vdat")
        n = nrow * ncol
        if row["value_count"] != n or row["sample_size_bytes"] != len(sample):
            fail(f"{stem}: index counts wrong")
        if row["sha256"] != hashlib.sha256(sample).hexdigest():
            fail(f"{stem}: sha256 mismatch")
        vals = struct.unpack(f"<{n}d", sample)
        if any(not (math.isfinite(x) and x > 0.0) for x in vals):
            fail(f"{stem}: non-finite or non-positive values")
        vmin, vmax = min(vals), max(vals)
        if vmin == vmax:
            fail(f"{stem}: constant sample")
        if row["min"] != vmin or row["max"] != vmax:
            fail(f"{stem}: index min/max differ from stored values")
        cnt = collections.Counter(vals)
        mode_n = cnt.most_common(1)[0][1]
        if mode_n / n >= MODE_LIMIT:
            fail(f"{stem}: one value fills {mode_n / n:.3f} of the sample")
        if len(cnt) / n < DISTINCT_MIN:
            fail(f"{stem}: distinct fraction {len(cnt) / n:.3f} < {DISTINCT_MIN}")
        if row["distinct_values"] != len(cnt) or abs(row["mode_fraction"] - mode_n / n) > 1e-6:
            fail(f"{stem}: index distinct/mode statistics differ")
        varying = sum(1 for c in range(ncol) if len(set(vals[c * nrow:(c + 1) * nrow])) > 1)
        if varying / ncol < SNAPSHOT_VARIATION_MIN:
            fail(f"{stem}: only {varying}/{ncol} snapshots vary along the line")
        # Every sample must reach seismic slip rates (> 1e-3 m/s) and span at
        # least 6 decades below them (interseismic creep/locking). The
        # quasi-dynamic case's station 2 never locks below ~1e-10 m/s, so a
        # fixed locked threshold would reject a physically valid sample.
        if vmax <= 1e-3 or vmax / vmin < 1e6:
            fail(f"{stem}: slip-rate range {vmin:.3g}..{vmax:.3g} lacks the rupture regime or 6 decades of dynamic range")
        total_vals += n
        total_bytes += len(sample)
        print(f"ok {stem}: {nrow}x{ncol} min={vmin:.4g} max={vmax:.4g} mode={mode_n / n:.3f} "
              f"distinct={len(cnt) / n:.3f} varying_snapshots={varying}/{ncol}")
    man = tomllib.load(open(manifest_path, "rb"))
    prim = [s for s in man["series"] if s.get("id") == series_id]
    if len(prim) != 1:
        fail("manifest series entry missing")
    s = prim[0]
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(idx)}/{total_bytes}")
    print(f"verify ok: samples={len(idx)} values={total_vals} bytes={total_bytes}")


if __name__ == "__main__":
    main()
