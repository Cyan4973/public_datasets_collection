#!/usr/bin/env python3
"""Independent verification for nasa_pds_cassini_caps_els_raw_counts_u16.

Does NOT import els_common.py or build.py. Re-reads every local .DAT,
re-applies the same row policy with a separate byte-slice code path
(keep a 40-byte record iff byte 14 (COLLAPSE_FLAG) == 3 and none of the 8
big-endian DATA words in bytes 25-40 is 0xFFFF), converts to little-endian
and compares byte-for-byte with each emitted sample. Then checks the index,
hashes, degeneracy and manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import sys
import tomllib
from array import array

DATASET_ID = "nasa_pds_cassini_caps_els_raw_counts_u16"
SERIES_ID = "cassini_caps_els_anode_counts_u16"
EXPECTED_SAMPLES = 90


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", flush=True)
    sys.exit(1)


def redecode(buf: bytes) -> tuple[bytes, int, int, int]:
    if len(buf) % 40:
        fail("DAT length not a multiple of 40")
    kept = bytearray()
    nflag = nfill = 0
    mv = memoryview(buf)
    for off in range(0, len(buf), 40):
        if buf[off + 13] != 3:
            nflag += 1
            continue
        d = mv[off + 24:off + 40]
        if any(d[k] == 0xFF and d[k + 1] == 0xFF for k in range(0, 16, 2)):
            nfill += 1
            continue
        kept += d
    a = array("H")
    a.frombytes(bytes(kept))
    if sys.byteorder == "little":
        a.byteswap()  # source is MSB-first
    return a.tobytes(), len(kept) // 16, nflag, nfill


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, rdir = a.data_root, a.recipe_dir
    with open(os.path.join(rdir, "products.tsv"), encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        prods = [dict(zip(hdr, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    if len(prods) != EXPECTED_SAMPLES or len({p["product_id"] for p in prods}) != EXPECTED_SAMPLES:
        fail("products.tsv must list 90 distinct products")
    if len({p["month"] for p in prods}) != EXPECTED_SAMPLES:
        fail("products.tsv must have one product per month")
    for p in prods:
        if not p["dir"].startswith("/DATA/SATURN/"):
            fail(f"{p['product_id']}: not a SATURN directory")
    rows = [json.loads(ln) for ln in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) if ln.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
    if len(on_disk) != EXPECTED_SAMPLES:
        fail(f"{len(on_disk)} .bin files in {sdir}")

    total_bytes = total_vals = gt255 = 0
    gmax = 0
    shapes = []
    for p, row in zip(prods, rows):
        pid = p["product_id"]
        if row.get("source_product_id") != pid:
            fail(f"index order mismatch at {pid}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(k) != v:
                fail(f"{pid}: index {k}={row.get(k)!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{pid}.bin":
            fail(f"{pid}: sample_path {row['sample_path']}")
        src = os.path.join(root, "downloads", DATASET_ID, pid, pid + ".DAT")
        buf = open(src, "rb").read()
        if len(buf) != int(p["size_bytes"]) or len(buf) != int(p["rows"]) * 40:
            fail(f"{pid}: DAT size {len(buf)}")
        if hashlib.md5(buf).hexdigest() != p["md5"]:
            fail(f"{pid}: DAT md5")
        expect, nkept, nflag, nfill = redecode(buf)
        if nflag / int(p["rows"]) > 0.05:
            fail(f"{pid}: COLLAPSE_FLAG!=3 share {nflag / int(p['rows']):.4f} > 5%")
        got = open(os.path.join(root, row["sample_path"]), "rb").read()
        if got != expect:
            fail(f"{pid}: sample bytes differ from independent re-decode")
        if (row["sample_size_bytes"] != len(got) or row["value_count"] != len(got) // 2
                or row["sample_shape"] != [nkept, 8] or row["rows_kept"] != nkept
                or row["rows_dropped_collapse_flag"] != nflag or row["rows_dropped_fill"] != nfill
                or row["rows_total"] != int(p["rows"])):
            fail(f"{pid}: index size/count fields")
        if row["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{pid}: sha256")
        if nkept < 50_000:
            fail(f"{pid}: only {nkept} kept rows")
        vals = array("H")
        vals.frombytes(got)
        if sys.byteorder != "little":
            vals.byteswap()
        mn, mx = min(vals), max(vals)
        if (mn, mx) != (row["min"], row["max"]):
            fail(f"{pid}: index min/max")
        if mx > 65504:
            fail(f"{pid}: value {mx} above VALID_MAXIMUM 65504 (fill leaked?)")
        for k in range(8):
            col = vals[k::8]
            if min(col) == max(col):
                fail(f"{pid}: anode {k + 1} constant")
        cnt = collections.Counter(vals)
        top = cnt.most_common(1)[0][1] / len(vals)
        if len(cnt) < 30 or top >= 0.8:
            fail(f"{pid}: degenerate (distinct={len(cnt)}, top share={top:.3f})")
        zf = cnt.get(0, 0) / len(vals)
        if zf >= 0.9:
            fail(f"{pid}: zero fraction {zf:.3f}")
        g = sum(c for v, c in cnt.items() if v > 255)
        gt255 += g
        gmax = max(gmax, mx)
        total_bytes += len(got)
        total_vals += len(vals)
        shapes.append(len(vals))
        print(f"ok {pid} kept={nkept} dflag={nflag} dfill={nfill} distinct={len(cnt)} zero={zf:.4f} "
              f"gt255={g / len(vals):.4f} max={mx}", flush=True)

    if gmax <= 255 or gt255 / total_vals < 0.01:
        fail("upper byte essentially unused; series would be hollow at 16 bits")
    shapes.sort()
    med = shapes[len(shapes) // 2]
    if med < 1000 or total_vals < 10_000:
        fail("below acceptance floor")
    man = tomllib.load(open(os.path.join(rdir, "manifest.toml"), "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    s = prim[0]
    if s["sample_count"] != EXPECTED_SAMPLES or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != "
             f"{EXPECTED_SAMPLES}/{total_bytes}")
    print(f"VERIFY OK samples={EXPECTED_SAMPLES} values={total_vals} bytes={total_bytes} median_values={med} "
          f"max={gmax} gt255_share={gt255 / total_vals:.4f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
