#!/usr/bin/env python3
"""Validation and build logic for nci_ga_wa_radiometric_line_eu_k_f32.

Subcommands:
  check-das  <das> <row-key>          validate a downloaded .das against files.tsv
  check-dods <dods> <row-key> <var>   validate a downloaded .dods projection
  build      --recipe --data-root     emit samples and the sample index

Pure standard library. Exit code 3 means "semantically invalid upstream
payload" (do not retry), other non-zero codes mean transport/format damage.
"""
import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dods  # noqa: E402

DATASET_ID = "nci_ga_wa_radiometric_line_eu_k_f32"
SERIES = {
    "uranium": "wa_airborne_gamma_eu_ppm_f32",
    "potassium": "wa_airborne_gamma_k_pct_f32",
}
LICENCE = "CC BY 4.0 (C) State of Western Australia (Department of Mines, Industry Regulation and Safety)"
K_MAX_CONCENTRATION = 12.0
LATTICE_DECIMALS = 4          # every kept file stores U and K on a 1e-4 tick lattice
LATTICE_MIN_SHARE = 0.999     # share of values that must sit on the 1e-4 lattice
COARSE_MAX_SHARE = 0.5        # a 1e-3-quantized file would put ~100% on the 1e-3 lattice
U_MAX_CONCENTRATION = 1000.0


class Invalid(Exception):
    pass


def f32(x):
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


def load_files(recipe):
    rows = []
    with open(os.path.join(recipe, "files.tsv")) as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            r["points"] = int(r["points"])
            for k in ("k_min", "k_max", "u_min", "u_max"):
                r[k] = float(r[k])
            rows.append(r)
    return rows


def row_by_key(recipe, key):
    for r in load_files(recipe):
        if r["file"] == key:
            return r
    raise SystemExit("unknown files.tsv key %s" % key)


def das_var(das, name):
    m = re.search(r"\n    %s \{\n(.*?)\n    \}" % re.escape(name), das, re.S)
    return m.group(1) if m else None


def das_global(das, key):
    m = re.search(r'\n        String %s "((?:[^"\\]|\\.)*)";' % re.escape(key), das, re.S)
    return m.group(1) if m else None


def check_das(text, row):
    lic = das_global(text, "licence")
    if lic != LICENCE:
        raise Invalid("licence attribute %r != pinned %r" % (lic, LICENCE))
    kw = das_global(text, "keywords") or ""
    if "NASVD" not in kw:
        raise Invalid("NASVD keyword missing")
    for var, lo, hi in (("potassium", row["k_min"], row["k_max"]), ("uranium", row["u_min"], row["u_max"])):
        blk = das_var(text, var)
        if blk is None:
            raise Invalid("DAS lacks %s" % var)
        m = re.search(r"Float32 actual_range (\S+), (\S+);", blk)
        if not m or f32(m.group(1)) != f32(lo) or f32(m.group(2)) != f32(hi):
            raise Invalid("%s actual_range %s differs from pinned %r..%r" % (var, m and m.groups(), lo, hi))
        if not re.search(r"Float32 _FillValue 9\.96921E36;", blk):
            raise Invalid("%s _FillValue is not 9.96921E36" % var)
    return "das ok"


def decode(blob, var, row):
    """Return (little-endian float32 bytes without fill, n_fill, min, max)."""
    _, n, payload = dods.split(blob, var, row["points"])
    le = dods.be_to_le(payload)
    kept, nfill = dods.drop_fill_le(le)
    a = array.array("f")
    a.frombytes(kept)
    if len(a) < 1000:
        raise Invalid("%s: only %d non-fill values" % (var, len(a)))
    lo, hi = min(a), max(a)
    if lo != lo or hi != hi or abs(lo) == float("inf") or abs(hi) == float("inf"):
        raise Invalid("%s: NaN/inf present" % var)
    if any(x != x for x in a):
        raise Invalid("%s: NaN present" % var)
    return kept, nfill, lo, hi


def lattice_share(a, decimals):
    s = 10 ** decimals
    pk = struct.Struct("<f")
    hit = 0
    for x in a:
        if pk.unpack(pk.pack(round(x * s) / s))[0] == x:
            hit += 1
    return hit / len(a)


def modal_gap(a, decimals):
    """Most common spacing (in lattice ticks) between consecutive distinct values.
    NASVD concentration files fill the 1e-4 grid densely (modal gap 1 tick);
    count-quantized files (e.g. P1044, P1081) have modal gaps of 7 or 62 ticks."""
    s = 10 ** decimals
    d = sorted({round(x * s) for x in a})
    gaps = {}
    for i in range(len(d) - 1):
        g = d[i + 1] - d[i]
        gaps[g] = gaps.get(g, 0) + 1
    return max(gaps.items(), key=lambda kv: (kv[1], -kv[0]))[0]


def linear_run_share(a):
    """Share of points whose first difference equals the previous one
    (piecewise-linear interpolation/upsampling, e.g. P1081: ~20%)."""
    n = 0
    for i in range(2, len(a)):
        if a[i] - a[i - 1] == a[i - 1] - a[i - 2]:
            n += 1
    return n / len(a)


def check_lattice(var, kept):
    a = array.array("f")
    a.frombytes(kept)
    fine = lattice_share(a, LATTICE_DECIMALS)
    coarse = lattice_share(a, LATTICE_DECIMALS - 1)
    if fine < LATTICE_MIN_SHARE or coarse > COARSE_MAX_SHARE:
        raise Invalid("%s tick lattice: %.5f on 1e-%d, %.5f on 1e-%d"
                      % (var, fine, LATTICE_DECIMALS, coarse, LATTICE_DECIMALS - 1))
    gap = modal_gap(a, LATTICE_DECIMALS)
    if gap != 1:
        raise Invalid("%s modal distinct-value gap is %d ticks of 1e-%d (count-quantized)" % (var, gap, LATTICE_DECIMALS))
    lin = linear_run_share(a)
    if lin > 0.01:
        raise Invalid("%s linear-run share %.4f (interpolated/upsampled)" % (var, lin))
    return fine, coarse


def check_values(var, row, lo, hi):
    plo, phi = (row["u_min"], row["u_max"]) if var == "uranium" else (row["k_min"], row["k_max"])
    tol = 1e-3
    if abs(lo - plo) > tol or abs(hi - phi) > tol:
        raise Invalid("%s data range %r..%r disagrees with pinned actual_range %r..%r" % (var, lo, hi, plo, phi))
    if not lo < 0:
        raise Invalid("%s minimum %r is not negative (clipped processing)" % (var, lo))
    cap = K_MAX_CONCENTRATION if var == "potassium" else U_MAX_CONCENTRATION
    if hi > cap:
        raise Invalid("%s maximum %r above concentration-era cap %r" % (var, hi, cap))


def cmd_check_das(args):
    row = row_by_key(args.recipe, args.key)
    text = open(args.das, encoding="utf-8", errors="replace").read()
    print(check_das(text, row))


def cmd_check_dods(args):
    row = row_by_key(args.recipe, args.key)
    try:
        blob = open(args.dods, "rb").read()
        kept, nfill, lo, hi = decode(blob, args.var, row)
    except dods.DodsError as e:
        print("format: %s" % e)
        return 2
    check_values(args.var, row, lo, hi)
    fine, coarse = check_lattice(args.var, kept)
    print("%s n=%d fill=%d min=%r max=%r lattice1e-4=%.5f lattice1e-3=%.5f"
          % (args.var, row["points"], nfill, lo, hi, fine, coarse))
    return 0


def cmd_build(args):
    rows = load_files(args.recipe)
    dl = os.path.join(args.data_root, "downloads", DATASET_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index = []
    stats = {}
    for var, series in SERIES.items():
        out_dir = os.path.join(args.data_root, "samples", DATASET_ID, series)
        os.makedirs(out_dir, exist_ok=True)
        for old in os.listdir(out_dir):
            os.remove(os.path.join(out_dir, old))
        tot_v = tot_b = tot_fill = 0
        for r in rows:
            stem = r["file"][:-3]
            check_das(open(os.path.join(dl, "das", r["file"] + ".das"), encoding="utf-8", errors="replace").read(), r)
            blob = open(os.path.join(dl, "dods", "%s.%s.dods" % (stem, var)), "rb").read()
            kept, nfill, lo, hi = decode(blob, var, r)
            check_values(var, r, lo, hi)
            fine, coarse = check_lattice(var, kept)
            rel = os.path.join("samples", DATASET_ID, series, stem + ".bin")
            tmp = os.path.join(args.data_root, rel + ".tmp")
            with open(tmp, "wb") as f:
                f.write(kept)
            os.replace(tmp, os.path.join(args.data_root, rel))
            n = len(kept) // 4
            index.append({
                "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(kept), "value_count": n,
                "float_format": "ieee754",
                "survey": r["survey"], "source_file": r["file"], "survey_year": int(r["year"]),
                "source_variable": var, "source_points": r["points"], "fill_dropped": nfill,
                "min": lo, "max": hi, "lattice_1e4_share": round(fine, 6), "sha256": hashlib.sha256(kept).hexdigest(),
            })
            tot_v += n
            tot_b += len(kept)
            tot_fill += nfill
            print("%s %s n=%d fill=%d min=%r max=%r" % (series, stem, n, nfill, lo, hi))
        stats[series] = {"samples": len(rows), "values": tot_v, "bytes": tot_b, "fill_dropped": tot_fill}
        print("series %s samples=%d values=%d bytes=%d fill_dropped=%d" % (series, len(rows), tot_v, tot_b, tot_fill))
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as f:
        for e in index:
            f.write(json.dumps(e, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-das")
    p.add_argument("das")
    p.add_argument("key")
    p = sub.add_parser("check-dods")
    p.add_argument("dods")
    p.add_argument("key")
    p.add_argument("var", choices=sorted(SERIES))
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "check-das":
            return cmd_check_das(args) or 0
        if args.cmd == "check-dods":
            return cmd_check_dods(args)
        return cmd_build(args) or 0
    except Invalid as e:
        print("INVALID: %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
