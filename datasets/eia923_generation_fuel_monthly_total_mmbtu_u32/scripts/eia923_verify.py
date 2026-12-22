#!/usr/bin/env python3
"""Independent verifier for the EIA-923 Tot_MMBtu uint32 recipe.

Re-derives every sample with a separate regex-based SpreadsheetML scanner (no
ElementTree, no code shared with the builder), applies the same documented
row/missing-value policy, and compares byte-for-byte. Also checks source pins,
index fields, manifest totals, and rejects degenerate samples.
"""
import argparse
import csv
import hashlib
import html
import io
import json
import os
import re
import struct
import sys
import tomllib
import zipfile
from fractions import Fraction

DATASET_ID = "eia923_generation_fuel_monthly_total_mmbtu_u32"
SERIES_ID = "eia923_page1_tot_mmbtu_monthly_u32"
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
KEEP = set("ANT BIT LIG SUB RC WC SC SGC DFO RFO JF KER PC WO PG SGP NG BFG OG H2 "
           "AB MSB MSN MSW OBG OBL OBS BLQ LFG SLW TDF WDL WDS".split())
DROP = set("SUN WND WAT NUC GEO WH MWH OTH PUR".split())
NUM_RE = re.compile(r"^-?\d+(\.\d*)?([eE][+-]?\d+)?$")

ROW_RE = re.compile(rb"<row\b[^>]*/>|<row\b[^>]*>(.*?)</row>", re.S)
CELL_RE = re.compile(rb"<c\b([^>]*?)(?:/>|>(.*?)</c>)", re.S)
ATTR_R = re.compile(rb'\br="([A-Z]+)\d*"')
ATTR_T = re.compile(rb'\bt="([a-zA-Z]+)"')
V_RE = re.compile(rb"<v>(.*?)</v>", re.S)
T_RE = re.compile(rb"<t\b[^>]*>(.*?)</t>|<t\b[^>]*/>", re.S)


def fail(msg):
    print("VERIFY FAIL:", msg, file=sys.stderr)
    sys.exit(1)


def letters_to_idx(s):
    n = 0
    for ch in s:
        n = n * 26 + ch - 64
    return n - 1


def text_of(fragment):
    return html.unescape("".join((m.group(1) or b"").decode("utf-8") for m in T_RE.finditer(fragment)))


def sheet_bytes(xz):
    wb = xz.read("xl/workbook.xml").decode("utf-8")
    m = [x for x in re.finditer(r"<sheet\b[^>]*>", wb)
         if " ".join(html.unescape(re.search(r'name="([^"]*)"', x.group(0)).group(1)).split())
         == "Page 1 Generation and Fuel Data"]
    if len(m) != 1:
        fail("Page 1 sheet not uniquely named")
    rid = re.search(r'r:id="([^"]+)"', m[0].group(0)).group(1)
    rels = xz.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    for rel in re.finditer(r"<Relationship\b[^>]*>", rels):
        if re.search(r'\bId="%s"' % re.escape(rid), rel.group(0)):
            target = re.search(r'Target="([^"]+)"', rel.group(0)).group(1)
            path = target.lstrip("/") if target.startswith("/") else "xl/" + target
            return xz.read(path)
    fail("Page 1 relationship missing")


def shared(xz):
    if "xl/sharedStrings.xml" not in xz.namelist():
        return []
    raw = xz.read("xl/sharedStrings.xml")
    return [text_of(m.group(1) or b"") for m in re.finditer(rb"<si>(.*?)</si>|<si/>", raw, re.S)]


def rows(raw, sst):
    for m in ROW_RE.finditer(raw):
        body = m.group(1) or b""
        out = {}
        pos = 0
        for c in CELL_RE.finditer(body):
            attrs, inner = c.group(1), c.group(2) or b""
            r = ATTR_R.search(attrs)
            idx = letters_to_idx(r.group(1)) if r else pos
            pos = idx + 1
            t = ATTR_T.search(attrs)
            t = t.group(1).decode() if t else "n"
            v = V_RE.search(inner)
            vtxt = html.unescape(v.group(1).decode()) if v else None
            if t == "s":
                out[idx] = ("s", sst[int(vtxt)])
            elif t == "inlineStr":
                out[idx] = ("s", text_of(inner))
            elif t == "str":
                out[idx] = ("s", vtxt or "")
            elif t == "n":
                if vtxt is not None:
                    out[idx] = ("n", vtxt)
            else:
                out[idx] = ("x", vtxt or "")
        yield out


def key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def derive(outer_path, src):
    oz = zipfile.ZipFile(outer_path)
    raw = oz.read(src["inner_member"])
    xz = zipfile.ZipFile(io.BytesIO(raw))
    sst = shared(xz)
    hdr = None
    vals, nrows, dropped_ph, dropped_neg = [], 0, 0, 0
    bad = 0
    for i, r in enumerate(rows(sheet_bytes(xz), sst)):
        if hdr is None:
            k = {c: key(v) for c, (t, v) in r.items() if t == "s"}
            inv = {}
            for c, s in k.items():
                inv.setdefault(s, []).append(c)
            tc = [[c for c, s in k.items() if s.startswith("totmmbtu" + mo)] for mo in MONTHS]
            if "plantid" in inv and "reportedfueltypecode" in inv and all(len(x) == 1 for x in tc):
                hdr = (inv["plantid"][0], inv["reportedfueltypecode"][0],
                       (inv.get("state") or inv.get("plantstate"))[0], [x[0] for x in tc])
            elif i > 30:
                fail(f"{outer_path}: no header")
            continue
        pc, fc, sc, tcols = hdr
        plant = r.get(pc, ("s", ""))[1].strip()
        fuel = r.get(fc, ("s", ""))[1].strip().upper()
        if not plant and not fuel:
            continue
        if fuel in DROP:
            continue
        if fuel not in KEEP:
            fail(f"{outer_path}: unknown fuel {fuel}")
        if int(float(plant)) == 99999:
            continue
        if r.get(sc, ("s", ""))[1].strip().upper() == "PR":
            continue
        cells = [r.get(c) for c in tcols]
        if any(x is None or (x[0] == "s" and x[1].strip() in ("", ".")) for x in cells):
            dropped_ph += 1
            continue
        if all(x[0] == "n" and NUM_RE.match(x[1].strip()) and Fraction(x[1].strip()).denominator == 1
               for x in cells) and any(Fraction(x[1].strip()) < 0 for x in cells):
            dropped_neg += 1
            continue
        for x in cells:
            if x[0] != "n" or not NUM_RE.match(x[1].strip()):
                bad += 1
                continue
            fr = Fraction(x[1].strip())
            if fr.denominator != 1:
                bad += 1
                continue
            iv = int(fr)
            if iv < 0 or iv > 0xFFFFFFFF:
                bad += 1
                continue
            vals.append(iv)
        nrows += 1
    if hdr is None:
        fail(f"{outer_path}: no header")
    return vals, nrows, dropped_ph, dropped_neg, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(args.repo_root, args.data_dir)
    dl = os.path.join(data, "downloads", DATASET_ID)
    with open(args.sources, newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    idx_path = os.path.join(data, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    by_year = {r["data_year"]: r for r in index}
    if len(by_year) != len(index):
        fail("duplicate years in index")
    sample_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index):
        fail("sample directory does not match index")

    hashes = set()
    total_bytes = total_vals = 0
    for src in sources:
        year = int(src["year"])
        outer = os.path.join(dl, f"f923_{year}.zip")
        h = hashlib.sha256()
        with open(outer, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != src["sha256"] or os.path.getsize(outer) != int(src["size_bytes"]):
            fail(f"{outer}: source pin mismatch")
        vals, nrows, dropped_ph, dropped_neg, bad = derive(outer, src)
        if bad:
            if year in by_year:
                fail(f"{year}: has {bad} non-integer/out-of-range cells but was emitted")
            print(f"year={year} excluded (bad cells={bad}), consistent with build")
            continue
        if year not in by_year:
            fail(f"{year}: clean year missing from index")
        r = by_year[year]
        expect = struct.pack("<%dI" % len(vals), *vals)
        path = os.path.join(data, r["sample_path"])
        got = open(path, "rb").read()
        if got != expect:
            fail(f"{year}: sample bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(got),
            "value_count": len(vals), "plant_fuel_rows": nrows, "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{year}: index field {k}={r.get(k)!r} expected {v!r}")
        if r["sample_path"].startswith("/") or not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"{year}: bad sample_path")
        if len(vals) != 12 * nrows or len(vals) < 1000:
            fail(f"{year}: degenerate value count {len(vals)}")
        distinct = len(set(vals))
        zero_frac = vals.count(0) / len(vals)
        if distinct < 1000 or zero_frac >= 0.8 or max(vals) <= 65535:
            fail(f"{year}: degenerate sample distinct={distinct} zero_frac={zero_frac:.3f} max={max(vals)}")
        if r["sha256"] in hashes:
            fail(f"{year}: duplicate sample")
        hashes.add(r["sha256"])
        total_bytes += len(got)
        total_vals += len(vals)
        print(f"year={year} ok rows={nrows} values={len(vals)} distinct={distinct} "
              f"zero_frac={zero_frac:.3f} max={max(vals)} placeholder_rows_dropped={dropped_ph} negative_rows_dropped={dropped_neg}")

    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    s = ser[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
             f"but realized {len(index)} / {total_bytes}")
    print(f"VERIFY OK samples={len(index)} values={total_vals} bytes={total_bytes}")


if __name__ == "__main__":
    main()
