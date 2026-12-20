#!/usr/bin/env python3
"""Independent re-derivation of the MTBLS14653 intensity samples.

Does not import the build decoder (scripts/andi_cdf.py). It re-reads each
pinned .cdf with its own minimal netCDF classic header walker, derives the
record layout from the header (recsize = sum of record vsizes), unpacks every
scan's records with struct.iter_unpack through scan_index/point_count, and
re-checks the same contract as the build (globals, m/z 85..500 strictly
ascending per scan, one file-wide pad pair equal to 0x0000 or NC_FILL_SHORT
0x8001, intensity >= 1, per-scan total_intensity ==
sum of intensities, sum(point_count) == numrecs, exact file size). It then
compares every sample file value-for-value and by SHA-256, every index row,
and the manifest totals, and rejects constant or degenerate samples.

Usage: verify_samples.py DATA_ROOT RECIPE_DIR
"""
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

ID = "metabolights_mtbls14653_leco_gctof_andi_intensity_i32"
SERIES = "intensity_i32"
GLOBALS = {
    "experiment_type": "Centroided Mass Spectrum",
    "raw_data_mass_format": "Short",
    "raw_data_intensity_format": "Long",
    "test_ionization_mode": "Electron Impact",
}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
CODES = {1: "b", 2: "c", 3: "h", 4: "i", 5: "f", 6: "d"}


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def walk_header(b):
    """Minimal netCDF classic header walker -> (numrecs, dims, gatts, vars)."""
    if b[:3] != b"CDF" or b[3] not in (1, 2):
        fail("bad magic")
    off_fmt = ">i" if b[3] == 1 else ">q"
    off_len = 4 if b[3] == 1 else 8
    p = 4

    def i32():
        nonlocal p
        v = struct.unpack_from(">i", b, p)[0]
        p += 4
        return v

    def name():
        nonlocal p
        n = i32()
        s = b[p:p + n].decode("utf-8")
        p += (n + 3) // 4 * 4
        return s

    def atts():
        nonlocal p
        tag, n = i32(), i32()
        out = {}
        for _ in range(n if tag == 0x0C else 0):
            k = name()
            t, ne = i32(), i32()
            raw = b[p:p + ne * SIZES[t]]
            p += (ne * SIZES[t] + 3) // 4 * 4
            out[k] = raw.decode("latin-1").rstrip("\x00").strip() if t == 2 else \
                struct.unpack(">%d%s" % (ne, CODES[t]), raw)
        return out

    numrecs = struct.unpack_from(">I", b, p)[0]
    p += 4
    tag, n = i32(), i32()
    dims = [(name(), i32()) for _ in range(n if tag == 0x0A else 0)]
    gatts = atts()
    tag, n = i32(), i32()
    var = {}
    order = []
    for _ in range(n if tag == 0x0B else 0):
        k = name()
        nd = i32()
        dimids = [i32() for _ in range(nd)]
        a = atts()
        t, vsize = i32(), i32()
        begin = struct.unpack_from(off_fmt, b, p)[0]
        p += off_len
        var[k] = {"dimids": dimids, "atts": a, "type": t, "vsize": vsize, "begin": begin}
        order.append(k)
    return numrecs, dims, gatts, var, order


def fixed(b, v, n):
    if v["vsize"] != (n * SIZES[v["type"]] + 3) // 4 * 4:
        fail("fixed variable vsize mismatch")
    return struct.unpack_from(">%d%s" % (n, CODES[v["type"]]), b, v["begin"])


def rederive(b, run):
    numrecs, dims, gatts, var, order = walk_header(b)
    for k, want in GLOBALS.items():
        if gatts.get(k) != want:
            fail(f"{run}: global {k}={gatts.get(k)!r}")
    dn = [d[0] for d in dims]
    unlim = [i for i, d in enumerate(dims) if d[1] == 0]
    if len(unlim) != 1 or dn[unlim[0]] != "point_number":
        fail(f"{run}: point_number is not the single unlimited dimension")
    nscan = dims[dn.index("scan_number")][1]
    rec = [k for k in order if var[k]["dimids"][:1] == unlim]
    if sorted(rec) != ["intensity_values", "mass_values"]:
        fail(f"{run}: record variables {rec}")
    if var["mass_values"]["type"] != 3 or var["intensity_values"]["type"] != 4:
        fail(f"{run}: record variable types")
    if any(var[k]["dimids"] != unlim for k in rec):
        fail(f"{run}: record variables are not scalar per record")
    if var["mass_values"]["vsize"] != 4 or var["intensity_values"]["vsize"] != 4:
        fail(f"{run}: record vsizes")
    recsize = sum(var[k]["vsize"] for k in rec)
    start = min(var[k]["begin"] for k in rec)
    if sorted(var[k]["begin"] - start for k in rec) != [0, 4] or recsize != 8:
        fail(f"{run}: record layout")
    if start + numrecs * recsize != len(b):
        fail(f"{run}: file size {len(b)} != {start} + {numrecs} * {recsize}")
    # Build the per-record struct format in record order: short + 2 pad bytes, int.
    fmt = ">" + "".join("h2s" if k == "mass_values" else "i"
                        for k in sorted(rec, key=lambda k: var[k]["begin"]))
    if fmt.startswith(">h"):
        mpos, ppos, ipos = 0, 1, 2
    else:
        ipos, mpos, ppos = 0, 1, 2
    pc = fixed(b, var["point_count"], nscan)
    si = fixed(b, var["scan_index"], nscan)
    tic = fixed(b, var["total_intensity"], nscan)
    if sum(pc) != numrecs:
        fail(f"{run}: sum(point_count) != numrecs")
    out = []
    expect = 0
    pad0 = None
    for k in range(nscan):
        if si[k] != expect:
            fail(f"{run}: scan {k} scan_index {si[k]} != {expect}")
        n = pc[k]
        lo = start + recsize * si[k]
        prev = 84
        s = 0
        for t in struct.iter_unpack(fmt, b[lo:lo + recsize * n]):
            m, pad, i = t[mpos], t[ppos], t[ipos]
            if pad0 is None:
                if pad not in (b"\x00\x00", b"\x80\x01"):
                    fail(f"{run}: mass pad {pad!r} is neither zero nor NC_FILL_SHORT")
                pad0 = pad
            if pad != pad0 or not (prev < m <= 500) or i < 1:
                fail(f"{run}: scan {k} record ({m}, {pad!r}, {i}) violates contract")
            prev = m
            s += i
            out.append(i)
        if s != tic[k]:
            fail(f"{run}: scan {k} total_intensity {tic[k]} != {s}")
        expect += n
    return out, nscan


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    lines = open(os.path.join(recipe_dir, "runs.tsv"), encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    runs = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        manifest = tomllib.load(f)
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES} or series[SERIES]["role"] != "primary":
        fail(f"manifest series {sorted(series)}")
    idx_path = os.path.join(data_root, "index", ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if [r["run"] for r in index] != [r["run"] for r in runs]:
        fail("index rows do not match runs.tsv order")
    sample_dir = os.path.join(data_root, "samples", ID, SERIES)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(r["run"] + ".bin" for r in runs):
        fail("sample directory contents differ from runs.tsv")
    total_bytes = total_vals = 0
    gt16 = 0
    for r, row in zip(runs, index):
        run = r["run"]
        b = open(os.path.join(data_root, "downloads", ID, "cdf", run + ".cdf"), "rb").read()
        if len(b) != int(r["size_bytes"]) or hashlib.sha256(b).hexdigest() != r["sha256"]:
            fail(f"{run}: source size/sha256 mismatch")
        vals, nscan = rederive(b, run)
        rel = os.path.join("samples", ID, SERIES, run + ".bin")
        payload = open(os.path.join(data_root, rel), "rb").read()
        if len(payload) != 4 * len(vals):
            fail(f"{run}: sample size {len(payload)} != {4 * len(vals)}")
        if list(struct.unpack("<%di" % len(vals), payload)) != vals:
            fail(f"{run}: sample values differ from re-derivation")
        sha = hashlib.sha256(payload).hexdigest()
        want = {
            "dataset_id": ID, "series_id": SERIES, "sample_path": rel, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(vals), "role": "primary",
            "run": run, "batch": r["batch"], "source_sha256": r["sha256"], "scans": nscan,
            "min": min(vals), "max": max(vals),
            "n_above_65535": sum(1 for v in vals if v > 65535), "sha256": sha,
        }
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{run}: index field {k}={row.get(k)!r}, expected {v!r}")
        # Degeneracy / width-honesty guards.
        cnt = collections.Counter(vals)
        top = cnt.most_common(1)[0][1] / len(vals)
        if len(vals) < 1000 or len(cnt) < 256 or top > 0.5:
            fail(f"{run}: degenerate sample (n={len(vals)}, distinct={len(cnt)}, top share={top:.3f})")
        if want["max"] <= 65535:
            fail(f"{run}: max intensity {want['max']} fits in 16 bits")
        total_bytes += len(payload)
        total_vals += len(vals)
        gt16 += want["n_above_65535"]
        print(f"ok {run}: {len(vals)} values, max {want['max']}, distinct {len(cnt)}, "
              f">65535 {want['n_above_65535']}", flush=True)
    s = series[SERIES]
    if s["sample_count"] != len(runs) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(runs)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok: {len(runs)} samples, {total_vals} values, {total_bytes} bytes, "
          f"{100 * gt16 / total_vals:.4f}% of values > 65535")


if __name__ == "__main__":
    main()
