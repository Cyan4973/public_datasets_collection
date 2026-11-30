#!/usr/bin/env python3
"""Independent verification of nasa_pds_messenger_grs_hpge_gamma_spectra_u16.

Re-derives every expected sample from the downloaded GRS_RAW .dat files with
its own decoder (int.from_bytes for header fields, array('H') + byteswap for
the spectrum; no code shared with scripts/grs.py), applies the same row filter
and count gate, and byte-compares against the emitted samples. Also checks the
sample index, the sample directory listing, the dropped-row set, the manifest
totals, and rejects degenerate spectra.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
from array import array

DATASET_ID = "nasa_pds_messenger_grs_hpge_gamma_spectra_u16"
SERIES_ID = "grs_hpge_raw_3600s_spectrum_u16"
REC = 32792
NCH = 16384
LO, HI = 300_000, 1_000_000


def fail(msg):
    print("VERIFY FAILED: " + msg, file=sys.stderr)
    sys.exit(1)


def u(rec, a, b):
    return int.from_bytes(rec[a:b], "big")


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
    s = series[0]
    if (s["numeric_kind"], s["bit_width"], s["endianness"]) != ("uint", 16, "little"):
        fail("manifest dtype mismatch")

    lines = open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    products = [dict(zip(head, ln.split("\t"))) for ln in lines[1:]]
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_root = os.path.join(root, "samples", DATASET_ID, SERIES_ID)

    # FMT: confirm the 24-byte header + 16384 x 2-byte MSB HPGE_RAW layout.
    fmt = open(os.path.join(dl, "grs_hpge_raw.fmt"), encoding="ascii").read()
    if not re.search(r"NAME\s*=\s*HPGE_RAW.*?BYTES\s*=\s*32768.*?DATA_TYPE\s*=\s*MSB_UNSIGNED_INTEGER.*?START_BYTE\s*=\s*25.*?ITEMS\s*=\s*16384", fmt, re.S):
        fail("FMT HPGE_RAW layout")
    for name, start in (("ACCUM_TIME", 5), ("START_BIN", 15), ("NUMBER_OF_BINS", 17), ("MISSING_DATA_PACKETS", 21), ("BAD_DATA_FLAG", 23)):
        if not re.search(r"NAME\s*=\s*%s\s.*?START_BYTE\s*=\s*%d\s" % (name, start), fmt, re.S):
            fail(f"FMT {name} start byte")

    expected = {}   # relpath -> (bytes, meta)
    order = []
    dropped = []
    seen_hashes = set()
    for prod in products:
        doy = int(prod["doy"])
        stem = "grs_raw2011%03dzzz" % doy
        dat = os.path.join(dl, stem + ".dat")
        lbl = open(os.path.join(dl, stem + ".lbl"), encoding="ascii").read()
        size = os.path.getsize(dat)
        if size != int(prod["dat_bytes"]) or size % REC:
            fail(f"{stem}: size")
        nrows = size // REC
        for pat in (r"ROWS\s*=\s*%d\s" % nrows, r"ROW_BYTES\s*=\s*%d\s" % REC,
                    r'\^STRUCTURE\s*=\s*"GRS_HPGE_RAW\.FMT"', r'MISSION_PHASE_NAME\s*=\s*"MERCURY ORBIT"',
                    r'STANDARD_DATA_PRODUCT_ID\s*=\s*"GRS_HPGE_RAW_SPECTRA"'):
            if not re.search(pat, lbl):
                fail(f"{stem}: label lacks {pat}")
        h = hashlib.md5()
        q = 0
        with open(dat, "rb") as f:
            for i in range(nrows):
                rec = f.read(REC)
                h.update(rec)
                if not (u(rec, 4, 8) == 3600 and u(rec, 14, 16) == 0 and u(rec, 16, 18) == 1024
                        and u(rec, 20, 22) == 0 and u(rec, 22, 24) == 0):
                    continue
                q += 1
                arr = array("H")
                arr.frombytes(rec[24:])
                if sys.byteorder == "little":
                    arr.byteswap()          # now native = source values
                vals = arr.tolist()
                tot = sum(vals)
                mx, mn = max(vals), min(vals)
                orbit = u(rec, 12, 14)
                if mx == mn or mx >= 65535 or tot < LO or tot > HI:
                    dropped.append((stem, i))
                    continue
                le = array("H", vals)
                if sys.byteorder != "little":
                    le.byteswap()
                b = le.tobytes()
                rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem, "row%05d_orbit%04d.bin" % (i, orbit))
                zf = vals.count(0) / NCH
                if len(set(vals)) < 100 or zf > 0.5 or mx <= 255:
                    fail(f"{rel}: degenerate spectrum (distinct={len(set(vals))}, zero_fraction={zf:.3f}, max={mx})")
                dig = hashlib.sha256(b).digest()
                if dig in seen_hashes:
                    fail(f"{rel}: duplicate spectrum")
                seen_hashes.add(dig)
                expected[rel] = (b, {"source_row": i, "orbit_number": orbit, "total_counts": tot,
                                     "met": u(rec, 0, 4), "min": mn, "max": mx})
                order.append(rel)
        if h.hexdigest() != prod["dat_md5"]:
            fail(f"{stem}: md5 differs from manifest")
        if q != int(prod["rows_3600"]):
            fail(f"{stem}: {q} qualifying rows, pinned {prod['rows_3600']}")

    # sample directory listing
    found = set()
    for dp, _, files in os.walk(sample_root):
        for fn in files:
            found.add(os.path.relpath(os.path.join(dp, fn), root))
    if found != set(expected):
        fail(f"sample listing differs: extra={sorted(found - set(expected))[:5]} missing={sorted(set(expected) - found)[:5]}")
    for rel, (b, _) in expected.items():
        if open(os.path.join(root, rel), "rb").read() != b:
            fail(f"{rel}: bytes differ from re-derivation")

    # index
    idx = [json.loads(x) for x in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    if [r["sample_path"] for r in idx] != order:
        fail("index order/paths differ")
    for r in idx:
        meta = expected[r["sample_path"]][1]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * NCH, "value_count": NCH,
                "accum_time_s": 3600}
        want.update(meta)
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"index {r['sample_path']}: {k}={r.get(k)!r} expected {v!r}")

    # dropped set must match the build summary
    summ = json.load(open(os.path.join(root, "filtered", DATASET_ID, "build_summary.json")))
    if sorted((d["product"], d["row"]) for d in summ["dropped"]) != sorted(dropped):
        fail("dropped set differs from build summary")

    total = sum(len(b) for b, _ in expected.values())
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} vs realized {len(expected)}/{total}")
    if len(expected) < 20 or total < 100_000:
        fail("below floor")
    print(f"verify ok: {len(products)} products, {len(expected)} spectra, {total} bytes, dropped {len(dropped)}")


if __name__ == "__main__":
    main()
