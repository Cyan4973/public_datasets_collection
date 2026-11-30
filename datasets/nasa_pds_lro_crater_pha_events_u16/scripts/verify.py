#!/usr/bin/env python3
"""Independent verification for nasa_pds_lro_crater_pha_events_u16.

Does NOT import crater_l0.py: walks the CCSDS packets and unpacks the 12-bit
fields with a separate byte/nibble code path, then compares the result
byte-for-byte with every emitted sample and checks index, hashes and manifest
totals. Same missing-value policy as build: no values are dropped or imputed;
only the one packet truncated by the byte-range end is excluded; any
structural violation is fatal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array

DATASET_ID = "nasa_pds_lro_crater_pha_events_u16"
SERIES_ID = "lro_crater_pha_d1_d6_u16"
PREFIX_BYTES = 5_000_000
EXPECTED_SAMPLES = 48


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def redecode(buf: bytes, pid: str) -> tuple[bytes, int, int]:
    if struct.unpack(">I", buf[0:4])[0] != 200:
        fail(f"{pid}: FILEID")
    if buf[24:64].rstrip(b"\x00 ").decode("ascii") != pid:
        fail(f"{pid}: FILENAME in LRO header")
    pos, n = 64, len(buf)
    out = array("H")
    npk = 0
    while pos + 6 <= n:
        b0, b1 = buf[pos], buf[pos + 1]
        total = ((buf[pos + 4] << 8) | buf[pos + 5]) + 7
        if pos + total > n:
            break
        apid = ((b0 & 0x07) << 8) | b1
        if apid != 120 or (b0 >> 3) != 0b00001 or (buf[pos + 2] >> 6) != 3:
            fail(f"{pid}: packet at {pos}: apid/flags {b0:02x}{b1:02x}")
        if not (12 <= total <= 444) or (total - 12) % 9:
            fail(f"{pid}: packet at {pos}: length {total}")
        s10, s11 = buf[pos + 10], buf[pos + 11]
        testflag = (s11 >> 6) & 1
        serial = s11 & 0x1F
        if testflag or serial != 2 or (buf[pos + 6] & 0x80) or ((s10 & 0x0F) << 1 | s11 >> 7):
            fail(f"{pid}: packet at {pos}: secondary header flags")
        e = pos + 12
        stop = pos + total
        while e < stop:
            c = buf[e:e + 9]
            out.append((c[0] << 4) | (c[1] >> 4))
            out.append(((c[1] & 0x0F) << 8) | c[2])
            out.append((c[3] << 4) | (c[4] >> 4))
            out.append(((c[4] & 0x0F) << 8) | c[5])
            out.append((c[6] << 4) | (c[7] >> 4))
            out.append(((c[7] & 0x0F) << 8) | c[8])
            e += 9
        npk += 1
        pos = stop
    if n - pos >= 444:
        fail(f"{pid}: undecoded tail {n - pos}")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), len(out) // 6, npk


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, rdir = a.data_root, a.recipe_dir
    with open(os.path.join(rdir, "days.tsv"), encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        days = [dict(zip(hdr, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    if len(days) != EXPECTED_SAMPLES or len({d["day"] for d in days}) != EXPECTED_SAMPLES:
        fail("days.tsv must list 48 distinct days")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(idx_path) if ln.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
    if len(on_disk) != EXPECTED_SAMPLES:
        fail(f"{len(on_disk)} .bin files in {sdir}")

    total_bytes = 0
    global_max = 0
    global_gt255 = 0
    global_vals = 0
    for day, row in zip(days, rows):
        pid = day["filename"][:-4]
        if row["source_product_id"] != pid or row["day"] != day["day"]:
            fail(f"index order mismatch at {pid}")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(k) != v:
                fail(f"{pid}: index {k}={row.get(k)!r}")
        src = os.path.join(root, "downloads", DATASET_ID, day["filename"] + ".prefix")
        buf = open(src, "rb").read()
        if len(buf) != PREFIX_BYTES:
            fail(f"{pid}: prefix size {len(buf)}")
        expect, nev, npk = redecode(buf, pid)
        path = os.path.join(root, row["sample_path"])
        got = open(path, "rb").read()
        if got != expect:
            fail(f"{pid}: sample bytes differ from independent re-decode")
        if (row["sample_size_bytes"] != len(got) or row["value_count"] != len(got) // 2
                or row["events"] != nev or row["packets"] != npk or row["sample_shape"] != [nev, 6]):
            fail(f"{pid}: index size/count fields")
        if row["sha256"] != hashlib.sha256(got).hexdigest():
            fail(f"{pid}: sha256")
        if nev < 100_000:
            fail(f"{pid}: only {nev} events")
        vals = array("H")
        vals.frombytes(got)
        if sys.byteorder != "little":
            vals.byteswap()
        mx, mn = max(vals), min(vals)
        if mx > 4095:
            fail(f"{pid}: value {mx} exceeds 12-bit range")
        if (mn, mx) != (row["min"], row["max"]):
            fail(f"{pid}: index min/max")
        for k in range(6):
            col = vals[k::6]
            if min(col) == max(col):
                fail(f"{pid}: detector D{k + 1} constant")
        zf = vals.count(0) / len(vals)
        if zf > 0.9:
            fail(f"{pid}: degenerate zero fraction {zf:.3f}")
        g = sum(1 for v in vals if v > 255)
        global_gt255 += g
        global_vals += len(vals)
        global_max = max(global_max, mx)
        total_bytes += len(got)
        print(f"ok {pid} events={nev} packets={npk} zero={zf:.3f} gt255={g / len(vals):.4f} max={mx}", flush=True)

    if global_max < 4000 or global_gt255 == 0:
        fail("upper 12-bit range never used; series would be hollow")
    man = tomllib.load(open(os.path.join(rdir, "manifest.toml"), "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    if prim[0]["sample_count"] != EXPECTED_SAMPLES or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {EXPECTED_SAMPLES}/{total_bytes}")
    print(f"VERIFY OK samples={EXPECTED_SAMPLES} total_bytes={total_bytes} values={global_vals} "
          f"fraction_gt_255={global_gt255 / global_vals:.5f} max={global_max}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
