#!/usr/bin/env python3
"""Independent re-derivation and checks for msha_mines_quarterly_coal_production_tons_u32.

Does not import msha.py. Reads the zip member as one buffer, checks its CRC32
against the central directory, splits lines and fields on bytes by hand,
re-applies the same row policy, collects (MINE_ID, SUBUNIT_CD, CAL_QTR, value)
per year, sorts each year by (MINE_ID, SUBUNIT_CD, CAL_QTR) with its own code
and compares each yearly sample byte for byte. It also asserts that every
sample's re-derived keys are strictly increasing. (Upstream emits 2000-2002
in that key order but 2003-2026 in unordered export order; the build sorts
every year by the upstream key.)
Also checks index fields, the exact year set 2000-2025, per-year row bounds,
degeneracy (constant samples, >= 80 % single-value fill), the repository
floors, the 1 GB cap and the manifest totals.

Policy (same as build): COAL_METAL_IND 'C' only ('M' dropped, other fatal);
SUBUNIT_CD 01/03/04/05/06/12 kept, 02/17/30/99 dropped (positive values
there counted, fatal above 50), other fatal; CAL_YR 2000-2025 kept, other
years dropped; blank COAL_PRODUCTION on a kept row dropped (fatal above 1 %
of a year); non-digit or > 2^32-1 fatal; non-digit MINE_ID fatal; duplicate
coal (MINE_ID, SUBUNIT_CD, CAL_YR, CAL_QTR) fatal.
"""
import argparse
import json
import os
import struct
import sys
import tomllib
import zipfile
import zlib

DATASET_ID = "msha_mines_quarterly_coal_production_tons_u32"
SERIES_ID = "coal_production_tons_u32"
HEADER = (b"MINE_ID|CURR_MINE_NM|STATE|SUBUNIT_CD|SUBUNIT|CAL_YR|CAL_QTR|FISCAL_YR|"
          b"FISCAL_QTR|AVG_EMPLOYEE_CNT|HOURS_WORKED|COAL_PRODUCTION|COAL_METAL_IND")
KEEP_SUB = {b"01", b"03", b"04", b"05", b"06", b"12"}
DROP_SUB = {b"02", b"17", b"30", b"99"}
YEARS = range(2000, 2026)
DIGITS = frozenset(b"0123456789")


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def rederive(zpath):
    with zipfile.ZipFile(zpath) as zf:
        infos = zf.infolist()
        if [i.filename for i in infos] != ["MinesProdQuarterly.txt"]:
            fail(f"{zpath}: members {[i.filename for i in infos]}")
        buf = zf.read(infos[0])
        crc = infos[0].CRC
    if zlib.crc32(buf) != crc:
        fail("member CRC32 mismatch")
    lines = buf.split(b"\n")
    del buf
    if lines[-1] == b"":
        lines.pop()
    if lines[0].rstrip(b"\r") != HEADER:
        fail(f"header {lines[0][:200]!r}")
    vals = {y: [] for y in YEARS}
    blank = {y: 0 for y in YEARS}
    keys = set()
    drop_pos = 0
    for k in range(1, len(lines)):
        f = lines[k].rstrip(b"\r").split(b"|")
        if len(f) != 13:
            fail(f"line {k + 1}: {len(f)} fields")
        f = [x.strip(b' \t"') for x in f]
        if f[12] == b"M":
            continue
        if f[12] != b"C":
            fail(f"line {k + 1}: indicator {f[12]!r}")
        yr, qtr, sub, prod = f[5], f[6], f[3], f[11]
        if len(yr) != 4 or not set(yr) <= DIGITS or qtr not in (b"1", b"2", b"3", b"4"):
            fail(f"line {k + 1}: year/quarter {yr!r} {qtr!r}")
        if not f[0] or not set(f[0]) <= DIGITS:
            fail(f"line {k + 1}: MINE_ID {f[0]!r}")
        key = (f[0], sub, yr, qtr)
        if key in keys:
            fail(f"line {k + 1}: duplicate coal key {key}")
        keys.add(key)
        if prod and not set(prod) <= DIGITS:
            fail(f"line {k + 1}: COAL_PRODUCTION {prod!r}")
        if sub in DROP_SUB:
            if prod and int(prod) > 0:
                drop_pos += 1
            continue
        if sub not in KEEP_SUB:
            fail(f"line {k + 1}: subunit {sub!r}")
        y = int(yr)
        if y not in vals:
            continue
        if not prod:
            blank[y] += 1
            continue
        v = int(prod)
        if v > 0xFFFFFFFF:
            fail(f"line {k + 1}: value exceeds uint32")
        vals[y].append((int(f[0]), int(sub), int(qtr), v))
    if drop_pos > 50:
        fail(f"{drop_pos} positive values on non-extraction subunits")
    for y in YEARS:
        if blank[y] > 0.01 * max(1, len(vals[y])):
            fail(f"{y}: {blank[y]} blank values on extraction subunits")
    return vals, len(lines) - 1, drop_pos


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    zpath = os.path.join(root, "downloads", DATASET_ID, "MinesProdQuarterly.zip")
    vals, nlines, drop_pos = rederive(zpath)
    if nlines < 2_000_000:
        fail(f"only {nlines} data lines")
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) as fh:
        rows = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    expected = {f"samples/{DATASET_ID}/{SERIES_ID}/cal_yr_{y}.bin": y for y in YEARS}
    if set(by_path) != set(expected):
        fail(f"index paths differ from 2000-2025: {sorted(set(by_path) ^ set(expected))}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    if sorted(os.listdir(sdir)) != sorted(os.path.basename(p) for p in expected):
        fail(f"unexpected files in {sdir}")
    total_bytes = total_vals = total_zero = gt16 = 0
    counts = []
    for rel, y in sorted(expected.items(), key=lambda kv: kv[1]):
        row = by_path[rel]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4), ("cal_yr", y)):
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r} != {v!r}")
        recs = sorted(vals[y])
        for a_, b_ in zip(recs, recs[1:]):
            if a_[:3] >= b_[:3]:
                fail(f"{y}: re-derived keys not strictly increasing at {a_[:3]} / {b_[:3]}")
        v = [r[3] for r in recs]
        n = len(v)
        if not 1_500 <= n <= 12_000:
            fail(f"{y}: {n} values outside [1500, 12000]")
        exp = struct.pack(f"<{n}I", *v)
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != exp:
            fail(f"{rel}: bytes differ from independent re-derivation")
        if row["value_count"] != n or row["sample_size_bytes"] != len(got):
            fail(f"{rel}: index value_count/sample_size_bytes mismatch")
        stored = struct.unpack(f"<{n}I", got)
        lo, hi = min(stored), max(stored)
        if lo == hi:
            fail(f"{rel}: constant sample")
        if row.get("min") != lo or row.get("max") != hi:
            fail(f"{rel}: index min/max {row.get('min')}/{row.get('max')} != stored {lo}/{hi}")
        top = max({x: stored.count(x) for x in set(stored)}.values())
        if top >= 0.8 * n:
            fail(f"{rel}: one value fills {top / n:.1%} of the sample")
        if len(set(stored)) < 100:
            fail(f"{rel}: only {len(set(stored))} distinct values")
        zeros = stored.count(0)
        if abs(row.get("zero_fraction", -1) - round(zeros / n, 6)) > 1e-9:
            fail(f"{rel}: index zero_fraction mismatch")
        gt16 += sum(1 for x in stored if x > 65535)
        total_zero += zeros
        total_bytes += len(got)
        total_vals += n
        counts.append(n)
    counts.sort()
    median = (counts[12] + counts[13]) / 2
    if not ((total_vals >= 10_000 or total_bytes >= 100_000) and median >= 1_000):
        fail(f"floor: values={total_vals} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB")
    if gt16 == 0:
        fail("no value above 65535; hollow 32-bit series")
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok: {len(rows)} samples, {total_vals} values, {total_bytes} bytes, median {median}, "
          f"zero fraction {total_zero / total_vals:.4f}, >65535 {gt16 / total_vals:.4f}, "
          f"non-extraction positives {drop_pos}")


if __name__ == "__main__":
    main()
