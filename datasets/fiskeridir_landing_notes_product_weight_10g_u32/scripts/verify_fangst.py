#!/usr/bin/env python3
"""Independent verifier for fiskeridir_landing_notes_product_weight_10g_u32.

Does not import fangst.py. Re-reads every pinned year zip with its own reader
(csv.DictReader over the inflated member, Produktvekt converted with integer
string arithmetic instead of Decimal), applies the same policy (Dokumenttype 0
only; Salgslag 2/3/4/6 only; empty or negative Produktvekt dropped; > 2
decimals or >= 2^32 fatal) and re-derives every (year, Salgslag) sample with
struct '<I'. Then checks sample bytes and sha256, index fields, the expected
sample set, per-sample degeneracy (constant, >= 80% single-value fill, too few
distinct values), the 0.01 kg digit in >= 1% of every sample and in at least one
line of every landing month with >= 500 lines, the coarse lattice of the excluded organisations, the
floors, the 1 GB cap and the manifest totals.
"""
import argparse
import collections
import concurrent.futures
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "fiskeridir_landing_notes_product_weight_10g_u32"
SERIES_ID = "produktvekt_10g_u32"
YEARS = range(2018, 2024)
KEEP = {"2", "3", "4", "6"}
COARSE = {"7", "8"}
# the two known > 2-decimal lines of the pinned files (dropped, not rounded)
OFF_LATTICE = {(2022, "6", "274712", "1"): "9,576", (2022, "6", "274712", "2"): "8,184"}
csv.field_size_limit(1 << 24)


def fail(msg):
    sys.exit("VERIFY FAIL: " + msg)


def to_10g(s):
    """'' -> None, '-..' -> -1, 'a' / 'a,b' (<= 2 decimals) -> int 10 g units."""
    if s == "":
        return None
    neg = s[0] == "-"
    body = s[1:] if neg else s
    whole, sep, frac = body.partition(",")
    if not whole.isdigit() or not whole.isascii() or (sep and (not frac.isdigit() or not frac.isascii())):
        raise ValueError("malformed Produktvekt %r" % s)
    if len(frac) > 2:
        raise ValueError("Produktvekt %r has > 2 decimals" % s)
    if neg:
        return -1
    v = int(whole) * 100 + int((frac + "00")[:2])
    if v > 0xFFFFFFFF:
        raise ValueError("Produktvekt %r overflows uint32" % s)
    return v


def rederive(args):
    path, year, member = args
    out = collections.defaultdict(bytearray)
    month = collections.defaultdict(lambda: [0, 0])
    coarse = collections.defaultdict(lambda: [0, 0])
    dropped = off_seen = 0
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        if names != [member]:
            raise ValueError("%d: members %r" % (year, names))
        with zf.open(member) as raw:
            rd = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""),
                                delimiter=";", quotechar='"', strict=True)
            for rec in rd:
                if None in rec or None in rec.values():
                    raise ValueError("%d: ragged row %r" % (year, rec.get("Dokumentnummer")))
                dt = rec["Dokumenttype (kode)"].strip()
                if dt not in ("0", "1"):
                    raise ValueError("%d: Dokumenttype %r" % (year, dt))
                if dt != "0":
                    continue
                code = rec["Salgslag (kode)"].strip()
                pv = rec["Produktvekt"].strip()
                if OFF_LATTICE.get((year, code, rec["Dokumentnummer"].strip(), rec["Linjenummer"].strip())) == pv:
                    off_seen += 1
                    continue
                v = to_10g(pv)
                if code in KEEP:
                    if v is None or v < 0:
                        dropped += 1
                        continue
                    out[code] += struct.pack("<I", v)
                    m = month[(code, rec["Landingsmåned (kode)"].strip())]
                    m[0] += 1
                    m[1] += 1 if v % 10 else 0
                elif code in COARSE and v is not None and v >= 0:
                    c = coarse[code]
                    c[0] += 1
                    c[1] += 1 if v % 10 else 0
    if off_seen != sum(1 for k in OFF_LATTICE if k[0] == year):
        raise ValueError("%d: %d allow-listed off-lattice lines seen" % (year, off_seen))
    return year, {c: bytes(b) for c, b in out.items()}, dict(month), dict(coarse), dropped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    lines = open(os.path.join(a.recipe_dir, "scripts", "pins.tsv"), encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    pins = {int(r["year"]): r for r in (dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln)}
    if sorted(pins) != list(YEARS):
        fail("pinned years %r" % sorted(pins))
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    jobs = []
    for y in YEARS:
        p = os.path.join(dl, "fangstdata_%d.csv.zip" % y)
        if os.path.getsize(p) != int(pins[y]["zip_bytes"]):
            fail("%s size differs from pin" % p)
        jobs.append((p, y, pins[y]["member"]))

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for ln in open(idx_path, encoding="utf-8"):
        if not ln.strip():
            continue
        r = json.loads(ln)
        if r.get("dataset_id") != DATASET_ID or r.get("series_id") != SERIES_ID:
            fail("foreign index row %r" % r)
        for k, v in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                fail("index %s=%r for %s" % (k, r.get(k), r.get("sample_path")))
        if r["sample_path"] in index:
            fail("duplicate index path %s" % r["sample_path"])
        index[r["sample_path"]] = r

    try:
        with concurrent.futures.ProcessPoolExecutor(max_workers=len(jobs)) as ex:
            res = list(ex.map(rederive, jobs))
    except ValueError as e:
        fail(str(e))

    expected = set()
    sizes, tot_bytes = [], 0
    for year, groups, month, coarse, dropped in res:
        if len(groups) < 3:
            fail("%d: only %d included Salgslag groups" % (year, len(groups)))
        kept = sum(len(b) // 4 for b in groups.values())
        if dropped > 0.001 * (kept + dropped):
            fail("%d: %d dropped empty/negative lines" % (year, dropped))
        for code, (n, n10) in coarse.items():
            if n and n10 / n > 0.005:
                fail("%d: excluded Salgslag %s is not coarse (%.4f with 0.01 kg digit)" % (year, code, n10 / n))
        for (code, mo), (n, n10) in month.items():
            # use of the 0.01 kg digit is strongly seasonal (summer pot fisheries), so the
            # month rule only requires that it is not abandoned altogether
            if n >= 500 and n10 == 0:
                fail("%d Salgslag %s month %s: %d lines, none with a 0.01 kg digit (lattice switch?)" % (year, code, mo, n))
        for code, want in sorted(groups.items()):
            rel = "samples/%s/%s/%d_salgslag%s.bin" % (DATASET_ID, SERIES_ID, year, code)
            expected.add(rel)
            path = os.path.join(a.data_root, rel)
            with open(path, "rb") as fh:
                got = fh.read()
            if got != want:
                fail("%s differs from independent re-derivation" % rel)
            r = index.get(rel)
            if r is None:
                fail("%s missing from index" % rel)
            n = len(got) // 4
            vals = struct.unpack("<%dI" % n, got)
            if (r["value_count"] != n or r["sample_size_bytes"] != len(got)
                    or r["sha256"] != hashlib.sha256(got).hexdigest()
                    or r["min"] != min(vals) or r["max"] != max(vals)
                    or r["year"] != year or str(r["salgslag_code"]) != code):
                fail("index row mismatch for %s" % rel)
            cnt = collections.Counter(vals)
            if len(cnt) < 2:
                fail("%s is constant" % rel)
            top = cnt.most_common(1)[0][1] / n
            if top >= 0.8:
                fail("%s single-value fill %.3f" % (rel, top))
            if len(cnt) < 0.02 * n:
                fail("%s only %d distinct values of %d" % (rel, len(cnt), n))
            h = sum(1 for v in vals if v % 10) / n
            if h < 0.01:
                fail("%s 0.01 kg digit share %.4f" % (rel, h))
            sizes.append(n)
            tot_bytes += len(got)
            print("ok %s values=%d max=%d distinct=%d top_fill=%.4f hundredths=%.4f"
                  % (rel, n, max(vals), len(cnt), top, h), flush=True)
    if set(index) != expected:
        fail("index paths differ from expected: extra %r missing %r"
             % (sorted(set(index) - expected), sorted(expected - set(index))))
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set("samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, f) for f in os.listdir(sdir))
    if on_disk != expected:
        fail("stray or missing sample files: %r" % sorted(on_disk ^ expected))
    sizes.sort()
    med = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    tot_vals = sum(sizes)
    if not (tot_vals >= 10000 or tot_bytes >= 100000) or med < 1000:
        fail("floors: values=%d bytes=%d median=%s" % (tot_vals, tot_bytes, med))
    if tot_bytes > 1_000_000_000:
        fail("primary bytes %d over the 1 GB cap" % tot_bytes)
    man = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one series %s" % SERIES_ID)
    s = ser[0]
    if s["sample_count"] != len(sizes) or s["total_size_bytes"] != tot_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d"
             % (s["sample_count"], s["total_size_bytes"], len(sizes), tot_bytes))
    print("verify ok samples=%d values=%d bytes=%d median_values=%s" % (len(sizes), tot_vals, tot_bytes, med))


if __name__ == "__main__":
    main()
