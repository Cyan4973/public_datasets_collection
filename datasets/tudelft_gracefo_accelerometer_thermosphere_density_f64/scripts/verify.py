#!/usr/bin/env python3
"""Independent re-derivation and checks for the GRACE-FO v02c density samples.

Does not import the build parser. Each data row is split on whitespace into
exactly 12 tokens (date, time, time system, alt, lon, lat, lst, arglat,
dens_x, dens_mean, flag, flag_mean); the density token is converted with
exact rational arithmetic (integer mantissa * 10**exponent -> Fraction ->
correctly rounded float) and compared bit-for-bit to the stored float64.
Same policy as build: every numeric row kept, in file order; rows whose
density token is exactly '-Infinity' must have flag token '1.0' and are
dropped (count compared with the index); any other non-numeric token is fatal.

Also checks: license/format header text, sample index fields, manifest
sample_count / total_size_bytes, floors, non-degeneracy (non-constant,
>= 50% distinct values, < 1% float32-exact values), no duplicate samples,
auxiliary flag bytes equal to the flag token.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import statistics
import struct
import tomllib
import zipfile
from fractions import Fraction
from pathlib import Path

DATASET_ID = "tudelft_gracefo_accelerometer_thermosphere_density_f64"
PRIMARY = "density_kg_m3_f64"
AUX = "density_flag_u8"
NAME_RE = re.compile(r"^GC_DNS_ACC_(\d{4})_(\d{2})_v02c\.zip$")
DENS_TOKEN_RE = re.compile(r"^(-?)0\.(\d{8})E([+-]\d{2})$")
HEADER_MUST = (
    "Creative Commons Attribution 4.0 International (CC BY 4.0) License.",
    "Column  9:  e15.8  Density derived from accelerometer measurements (kg/m3)",
    "Fortran style format string: (a27,1x,f10.3,1X,f8.3,1X,f7.3,1X,f6.3,1X,f7.3,1X,e15.8,1X,e15.8,1X,f4.1,1X,f4.1)",
)


def token_to_float(tok: str) -> float:
    m = DENS_TOKEN_RE.match(tok)
    if not m:
        raise SystemExit(f"density token {tok!r} is not 0.dddddddd E+xx")
    sign, digits, exp = m.groups()
    q = Fraction(int(digits)) * Fraction(10) ** (int(exp) - 8)
    v = float(q)
    return -v if sign else v


def derive(zip_path: Path, name: str):
    year, month = (int(x) for x in NAME_RE.match(name).groups())
    with zipfile.ZipFile(zip_path) as zf:
        if zf.namelist() != [name[:-4] + ".txt"]:
            raise SystemExit(f"{name}: unexpected members")
        text = zf.read(name[:-4] + ".txt").decode("ascii")
    header = "\n".join(ln for ln in text.splitlines() if ln.startswith("#"))
    for h in HEADER_MUST:
        if h not in header:
            raise SystemExit(f"{name}: header text missing {h!r}")
    dens, flags = [], []
    n_neg_inf = 0
    prefix = f"{year:04d}-{month:02d}-"
    for ln in text.splitlines():
        if not ln or ln.startswith("#"):
            continue
        t = ln.split()
        if len(t) != 12:
            raise SystemExit(f"{name}: row with {len(t)} tokens: {ln!r}")
        if not t[0].startswith(prefix) or t[2] not in ("GPS", "UTC"):
            raise SystemExit(f"{name}: bad date/time-system tokens {t[:3]}")
        if t[10] not in ("0.0", "1.0"):
            raise SystemExit(f"{name}: bad flag token {t[10]!r}")
        if t[8] == "-Infinity":
            if t[10] != "1.0":
                raise SystemExit(f"{name}: -Infinity density without flag 1.0: {ln!r}")
            n_neg_inf += 1
            continue
        dens.append(token_to_float(t[8]))
        flags.append(1 if t[10] == "1.0" else 0)
    return dens, flags, n_neg_inf


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    recipe = Path(a.recipe_dir)
    ddir = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    pins = [r for r in csv.DictReader(open(recipe / "files.tsv", newline=""), delimiter="\t")
            if NAME_RE.match(r["file_name"])]
    pins.sort(key=lambda r: r["file_name"])
    rows = [json.loads(ln) for ln in open(root / "index" / DATASET_ID / "samples.jsonl")]
    by = {}
    for r in rows:
        by.setdefault(r["series_id"], []).append(r)
    if set(by) != {PRIMARY, AUX}:
        raise SystemExit(f"unexpected series in index: {sorted(by)}")
    if [r["source_file"] for r in by[PRIMARY]] != [p["file_name"] for p in pins]:
        raise SystemExit("primary index does not cover the 96 pinned months in order")
    if [r["source_file"] for r in by[AUX]] != [p["file_name"] for p in pins]:
        raise SystemExit("auxiliary index does not cover the 96 pinned months in order")

    seen = set()
    counts = []
    tot_vals = 0
    for pr, ar, pin in zip(by[PRIMARY], by[AUX], pins):
        name = pin["file_name"]
        zp = ddir / name
        if zp.stat().st_size != int(pin["size_bytes"]):
            raise SystemExit(f"{name}: size differs from pin")
        dens, flags, n_neg_inf = derive(zp, name)
        if pr.get("dropped_neg_infinity_rows") != n_neg_inf:
            raise SystemExit(f"{name}: dropped -Infinity count {pr.get('dropped_neg_infinity_rows')} != {n_neg_inf}")
        n = len(dens)
        expect = struct.pack(f"<{n}d", *dens)
        blob = (root / pr["sample_path"]).read_bytes()
        if blob != expect:
            raise SystemExit(f"{name}: primary sample bytes differ from independent re-derivation")
        fblob = (root / ar["sample_path"]).read_bytes()
        if fblob != bytes(flags):
            raise SystemExit(f"{name}: flag sample differs from re-derivation")
        for r, b, kind, width, esz in ((pr, blob, "float", 64, 8), (ar, fblob, "uint", 8, 1)):
            for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", kind), ("bit_width", width),
                         ("endianness", "little"), ("element_size_bytes", esz),
                         ("sample_size_bytes", len(b)), ("value_count", n)):
                if r.get(k) != v:
                    raise SystemExit(f"{name}: index {r['series_id']} field {k}={r.get(k)!r} != {v!r}")
            if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{r['series_id']}/"):
                raise SystemExit(f"{name}: bad sample_path {r['sample_path']}")
        if pr.get("float_format") != "ieee754" or pr.get("sha256") != hashlib.sha256(blob).hexdigest():
            raise SystemExit(f"{name}: index float_format/sha256 mismatch")
        if pr["min"] != min(dens) or pr["max"] != max(dens):
            raise SystemExit(f"{name}: index min/max mismatch")
        if pr["flagged_values"] != sum(flags):
            raise SystemExit(f"{name}: flagged count mismatch")
        # Degeneracy / width honesty.
        if n < 1000 or min(dens) == max(dens):
            raise SystemExit(f"{name}: degenerate ({n} values)")
        distinct = len(set(dens))
        if distinct < 0.5 * n:
            raise SystemExit(f"{name}: only {distinct}/{n} distinct values")
        f32_exact = sum(1 for v in dens if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        if f32_exact > 0.01 * n:
            raise SystemExit(f"{name}: {f32_exact}/{n} values are float32-exact")
        h = hashlib.sha256(blob).digest()
        if h in seen:
            raise SystemExit(f"{name}: duplicate sample")
        seen.add(h)
        counts.append(n)
        tot_vals += n
        if any(v != v or v in (float("inf"), float("-inf")) for v in dens):
            raise SystemExit(f"{name}: non-finite value in primary")
        print(f"ok {name} values={n} distinct={distinct} flagged={sum(flags)} neginf_dropped={n_neg_inf} "
              f"nonpos={sum(1 for v in dens if v <= 0)} f32_exact={f32_exact}")

    series = {s["id"]: s for s in manifest["series"]}
    for sid in (PRIMARY, AUX):
        rs = by[sid]
        n_s = len(rs)
        n_b = sum(r["sample_size_bytes"] for r in rs)
        if series[sid]["sample_count"] != n_s or series[sid]["total_size_bytes"] != n_b:
            raise SystemExit(f"manifest {sid}: sample_count/total_size_bytes {series[sid]['sample_count']}/"
                             f"{series[sid]['total_size_bytes']} != realized {n_s}/{n_b}")
    prim_bytes = sum(r["sample_size_bytes"] for r in by[PRIMARY])
    med = statistics.median(counts)
    if tot_vals < 10000 or med < 1000 or prim_bytes > 1_000_000_000:
        raise SystemExit(f"floor/cap violated: values={tot_vals} median={med} bytes={prim_bytes}")
    print(f"verify ok samples={len(counts)} values={tot_vals} bytes={prim_bytes} median_values={med}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
