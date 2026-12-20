#!/usr/bin/env python3
"""Independent re-derivation and checks for census_cbp_county_naics_annual_payroll_kusd_u32.

Does not import cbp.py. Reads each pinned zip member as one buffer, checks its
CRC32 against resources.tsv, splits lines/fields by hand (no csv module),
re-applies the same missing-value policy and compares the result byte for
byte with the emitted sample. Also checks index fields, the emitted year set
(all 26 NAICS-era years 1998-2023), degeneracy (constant series, >= 80 %
single-value fill), the repository floors and the manifest totals.

Policy (same as build): 1998-2006 rows with a non-empty empflag letter A-M
are withheld (ap must be 0) and dropped; 2007-2023 rows with ap_nf D/S/N are
withheld (ap must be 0) and dropped, ap_nf G/H/J kept; anything else fatal.
"""
import argparse
import collections
import json
import os
import struct
import sys
import tomllib
import zlib
import zipfile

DATASET_ID = "census_cbp_county_naics_annual_payroll_kusd_u32"
SERIES_ID = "ap_kusd_u32"
HERE = os.path.dirname(os.path.abspath(__file__))


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_resources():
    with open(os.path.join(HERE, "resources.tsv"), encoding="ascii") as fh:
        lines = fh.read().splitlines()
    cols = lines[0].split("\t")
    res = {}
    for ln in lines[1:]:
        if ln:
            d = dict(zip(cols, ln.split("\t")))
            res[int(d["year"])] = d
    return res


def rederive(zpath, member, crc_hex, size, year):
    with zipfile.ZipFile(zpath) as zf:
        names = zf.namelist()
        if names != [member]:
            fail(f"{zpath}: members {names}")
        buf = zf.read(member)
    if len(buf) != size or f"{zlib.crc32(buf):08x}" != crc_hex:
        fail(f"{zpath}: member size/CRC mismatch")
    lines = buf.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    def fields(line):
        if line.endswith(b"\r"):
            line = line[:-1]
        return [f.strip(b'"').decode("latin-1") for f in line.split(b",")]
    hdr = [h.lower() for h in fields(lines[0])]
    col = {h: i for i, h in enumerate(hdr)}
    for need in ("fipstate", "fipscty", "naics", "ap"):
        if need not in col:
            fail(f"{year}: missing column {need}")
    flagcol = "empflag" if year <= 2006 else "ap_nf"
    if flagcol not in col or (year <= 2006 and "ap_nf" in col):
        fail(f"{year}: flag column layout unexpected {hdr}")
    iap, iflag, ist, icty = col["ap"], col[flagcol], col["fipstate"], col["fipscty"]
    vals = []
    dropped = collections.Counter()
    for k, line in enumerate(lines[1:], start=2):
        f = fields(line)
        if len(f) != len(hdr):
            fail(f"{year} line {k}: field count {len(f)}")
        if not (f[ist].isdigit() and len(f[ist]) == 2 and f[icty].isdigit() and len(f[icty]) == 3):
            fail(f"{year} line {k}: bad FIPS")
        a, fl = f[iap], f[iflag]
        if not a.isdigit():
            fail(f"{year} line {k}: ap {a!r}")
        v = int(a)
        if year <= 2006:
            withheld = fl != ""
            if withheld and not (len(fl) == 1 and "A" <= fl <= "M"):
                fail(f"{year} line {k}: empflag {fl!r}")
        else:
            if fl in ("G", "H", "J"):
                withheld = False
            elif fl in ("D", "S", "N"):
                withheld = True
            else:
                fail(f"{year} line {k}: ap_nf {fl!r}")
        if withheld:
            if v != 0:
                fail(f"{year} line {k}: withheld row with ap={v}")
            dropped[fl] += 1
            continue
        if v > 0xFFFFFFFF:
            fail(f"{year} line {k}: ap exceeds uint32")
        vals.append(v)
    return vals, len(lines) - 1, dropped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    res = read_resources()
    if sorted(res) != list(range(1998, 2024)):
        fail("resources.tsv must list 1998..2023")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        rows = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    expected_paths = {f"samples/{DATASET_ID}/{SERIES_ID}/cbp{y}co.bin": y for y in res}
    if set(by_path) != set(expected_paths):
        fail(f"index paths differ from the 26 expected years: {sorted(set(by_path) ^ set(expected_paths))}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    if on_disk != sorted(os.path.basename(p) for p in expected_paths):
        fail(f"sample dir content unexpected: {on_disk}")
    counts = []
    total_bytes = 0
    gt_total = 0
    for rel, year in sorted(expected_paths.items(), key=lambda kv: kv[1]):
        r = res[year]
        row = by_path[rel]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r} != {v!r}")
        zpath = os.path.join(root, "downloads", DATASET_ID, f"cbp{year % 100:02d}co.zip")
        if os.path.getsize(zpath) != int(r["zip_size"]):
            fail(f"{zpath}: size differs from pin")
        vals, nrows, dropped = rederive(zpath, r["member"], r["crc32"], int(r["member_size"]), year)
        expect = struct.pack(f"<{len(vals)}I", *vals)
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != expect:
            fail(f"{rel}: bytes differ from independent re-derivation")
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(got):
            fail(f"{rel}: index value_count/sample_size_bytes mismatch")
        if row.get("min") != min(vals) or row.get("max") != max(vals):
            fail(f"{rel}: index min/max mismatch")
        c = collections.Counter(vals)
        top = c.most_common(1)[0][1]
        if len(c) < 2:
            fail(f"{rel}: constant sample")
        if top / len(vals) >= 0.80:
            fail(f"{rel}: single value fills {top / len(vals):.1%}")
        gt = sum(1 for v in vals if v > 65535)
        gt_total += gt
        counts.append(len(vals))
        total_bytes += len(got)
        print(f"ok {year}: rows={nrows} kept={len(vals)} dropped={dict(dropped)} distinct={len(c)} "
              f"max={max(vals)} share_gt_65535={gt / len(vals):.4f}", flush=True)
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    tot_values = sum(counts)
    if not (tot_values >= 10000 or total_bytes >= 100000) or median < 1000:
        fail(f"floors not met: values={tot_values} bytes={total_bytes} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series ap_kusd_u32")
    s = prim[0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
             f"!= realized {len(counts)} / {total_bytes}")
    print(f"verify ok: samples={len(counts)} values={tot_values} bytes={total_bytes} median={median} "
          f"share_gt_65535={gt_total / tot_values:.4f}")


if __name__ == "__main__":
    main()
