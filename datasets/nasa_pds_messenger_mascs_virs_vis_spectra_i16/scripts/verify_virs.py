#!/usr/bin/env python3
"""Independent verification of nasa_pds_messenger_mascs_virs_vis_spectra_i16.

Re-derives every expected sample from the downloaded VIRS VIS .dat files with
its own decoder (int.from_bytes for header fields, array('h') + byteswap for
the spectrum; no code shared with scripts/virs.py), applies the same product
filters and invalid-value gate, and byte-compares against the emitted samples.
Also checks MD5s, labels, the FMT layout, the sample index, the sample
directory listing, the dropped set, the manifest totals, and rejects
degenerate or duplicate samples.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import statistics
from fractions import Fraction
import struct
import sys
import tomllib
from array import array

DATASET_ID = "nasa_pds_messenger_mascs_virs_vis_spectra_i16"
SERIES_ID = "virs_vis_edr_observation_dn_i16"
REC = 1102
HDR = 78
NVALID = 362
INVALID_FRAC = 0.001
LIT_MARGIN = 50      # DN per pixel above the median dark-row mean
LIT_MIN_FRAC = 0.01  # products with fewer lit spectra hold only dark noise


def fail(msg):
    print("VERIFY FAILED: " + msg, file=sys.stderr)
    sys.exit(1)


def u16(rec, start_1based):
    return int.from_bytes(rec[start_1based - 1:start_1based + 1], "big")


def label_values(path):
    vals = {}
    for line in open(path, encoding="latin-1"):
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k and k not in vals:
                vals[k] = v.strip().strip('"').strip()
    return vals


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-root", required=True)
    a = p.parse_args()
    root = a.data_root
    man = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest primary series missing")
    ms = series[0]
    if (ms["numeric_kind"], ms["bit_width"], ms["endianness"]) != ("int", 16, "little"):
        fail("manifest dtype mismatch")

    products = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8", newline=""), delimiter="\t"))
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_root = os.path.join(root, "samples", DATASET_ID, SERIES_ID)

    fmt = open(os.path.join(dl, "virs.fmt"), encoding="latin-1").read()
    for name, start, nbytes, dtype in (("BINNING", 65, 2, "MSB_UNSIGNED_INTEGER"), ("START_PIXEL", 67, 2, "MSB_UNSIGNED_INTEGER"),
                                       ("END_PIXEL", 69, 2, "MSB_UNSIGNED_INTEGER"), ("SPECTRUM_NUMBER", 71, 2, "MSB_UNSIGNED_INTEGER"),
                                       ("INT_TIME", 41, 2, "MSB_UNSIGNED_INTEGER"), ("DARK_FREQ", 47, 2, "MSB_UNSIGNED_INTEGER"),
                                       ("SPECTRUM_DATA", 79, 1024, "MSB_INTEGER")):
        pat = r"NAME\s*=\s*%s\s.*?BYTES\s*=\s*%d\s.*?DATA_TYPE\s*=\s*%s\s.*?START_BYTE\s*=\s*%d\s" % (name, nbytes, dtype, start)
        if not re.search(pat, fmt, re.S):
            fail(f"FMT layout for {name}")

    expected, dropped = [], []
    for pr in products:
        dat = os.path.join(dl, pr["dat_url"].rsplit("/", 1)[1])
        lbl = os.path.join(dl, pr["lbl_url"].rsplit("/", 1)[1])
        if md5(dat) != pr["dat_md5"] or md5(lbl) != pr["lbl_md5"]:
            fail(f"md5 {dat}")
        n = int(pr["rows"])
        raw = open(dat, "rb").read()
        if len(raw) != n * REC:
            fail(f"size {dat}")
        lab = label_values(lbl)
        if (lab.get("FILE_RECORDS"), lab.get("RECORD_BYTES"), lab.get("TARGET_NAME"), lab.get("STANDARD_DATA_PRODUCT_ID")) != (str(n), "1102", "MERCURY", "VIRSVIS"):
            fail(f"label {lbl}")
        if not lab.get("MISSION_PHASE_NAME", "").startswith("MERCURY ORBIT") or lab.get("^STRUCTURE", "").upper() != "VIRS.FMT":
            fail(f"label phase/structure {lbl}")
        timing = None
        darks = 0
        dark_means, light_means, temps = [], [], []
        out = array("h")
        for i in range(n):
            rec = raw[i * REC:(i + 1) * REC]
            if (u16(rec, 65), u16(rec, 67), u16(rec, 69)) != (1, 0, 361):
                fail(f"readout config {dat} row {i}")
            if u16(rec, 61) or u16(rec, 63):
                fail(f"lamp on {dat} row {i}")
            if u16(rec, 71) != i:
                fail(f"spectrum number {dat} row {i}")
            t = (u16(rec, 41), u16(rec, 45), u16(rec, 47))
            if timing is None:
                timing = t
            elif t != timing:
                fail(f"mixed timing {dat}")
            is_dark = bool(t[2]) and (i + 1) % t[2] == 0
            darks += is_dark
            spec = array("h", rec[HDR:])
            if sys.byteorder == "little":
                spec.byteswap()  # source is big-endian
            if any(spec[NVALID:]):
                fail(f"non-zero padding {dat} row {i}")
            out.extend(spec[:NVALID])
            (dark_means if is_dark else light_means).append(Fraction(sum(spec[:NVALID]), NVALID))
            temps.append(struct.unpack(">f", rec[48:52])[0])
        if timing != (int(pr["int_time"]), int(pr["period"]), int(pr["dark_freq"])) or darks != int(pr["dark_rows"]):
            fail(f"timing pins {dat}")
        zeros = out.count(0)
        stem = pr["dat_url"].rsplit("/", 1)[1].lower()[:-4]
        dark_level = statistics.median(dark_means)
        lit = sum(1 for m in light_means if m - dark_level > LIT_MARGIN)
        if zeros > INVALID_FRAC * len(out) or min(out) == max(out):
            dropped.append(stem)
            continue
        if lit < LIT_MIN_FRAC * len(light_means):
            dropped.append(stem)
            continue
        if sys.byteorder != "little":
            out.byteswap()
        meta = {"dark_level_dn": round(float(dark_level), 2), "lit_spectra": lit,
                "temp_1_median_c": round(sorted(temps)[len(temps) // 2], 3)}
        expected.append((f"{int(pr['ordinal']):04d}_{stem}.bin", out.tobytes(), n, zeros, meta))

    idx = [json.loads(ln) for ln in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    if len(idx) != len(expected):
        fail(f"index rows {len(idx)} != expected {len(expected)}")
    listing = sorted(f for f in os.listdir(sample_root))
    if listing != sorted(e[0] for e in expected):
        fail("sample directory listing differs from expected set")
    summary = json.load(open(os.path.join(root, "filtered", DATASET_ID, "build_summary.json")))
    if sorted(d["product"] for d in summary["dropped"]) != sorted(dropped):
        fail("dropped set differs")
    seen = set()
    total_bytes = total_vals = 0
    for row, (fname, data, n, zeros, meta) in zip(idx, expected):
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, fname)
        if row["sample_path"] != rel:
            fail(f"index order/path {row['sample_path']}")
        need = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(data),
                "value_count": len(data) // 2, **meta}
        for k, v in need.items():
            if row.get(k) != v:
                fail(f"index field {k} for {fname}")
        got = open(os.path.join(root, rel), "rb").read()
        if got != data:
            fail(f"sample bytes differ: {fname}")
        h = hashlib.sha256(got).hexdigest()
        if h in seen or row.get("sha256") != h:
            fail(f"duplicate or wrong hash: {fname}")
        seen.add(h)
        vals = array("h", got)
        if sys.byteorder != "little":
            vals.byteswap()
        if row.get("min") != min(vals) or row.get("max") != max(vals) or row.get("invalid_zero_values") != zeros:
            fail(f"index stats {fname}")
        if len(set(vals)) < 200 or max(vals) - min(vals) < 200:
            fail(f"degenerate sample {fname}")
        if len(vals) < 1000 or len(vals) != n * NVALID:
            fail(f"value count {fname}")
        total_bytes += len(got)
        total_vals += len(vals)
    if ms["sample_count"] != len(expected) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest totals: realized {len(expected)} samples / {total_bytes} bytes")
    print(f"verify=ok samples={len(expected)} values={total_vals} bytes={total_bytes} dropped={len(dropped)}")


if __name__ == "__main__":
    main()
