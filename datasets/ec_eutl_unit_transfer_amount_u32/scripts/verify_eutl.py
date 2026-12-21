#!/usr/bin/env python3
"""Independent verifier for ec_eutl_unit_transfer_amount_u32.

Re-derives every yearly sample without zipfile: it locates the NOTESD member
through the end-of-central-directory record, decodes the raw LZMA1 stream
(zip method 14) with lzma.LZMADecompressor, checks CRC32 and size itself, and
re-parses the CSV with csv.reader, looking columns up by header name. Same
missing-value policy as build: empty AMOUNT dropped, any other non-decimal
AMOUNT or a value above uint32 is fatal. Then it checks sample bytes, index
fields, degeneracy, floors and manifest totals.
"""
import argparse
import codecs
import csv
import json
import lzma
import os
import re
import struct
import sys
import tempfile
import tomllib
import zlib

DATASET_ID = "ec_eutl_unit_transfer_amount_u32"
SERIES_ID = "amount_u32"
csv.field_size_limit(1 << 24)


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def find_member(path, name):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - 65558))
        tail = f.read()
        i = tail.rfind(b"PK\x05\x06")
        if i < 0:
            fail("no end-of-central-directory record")
        _, _, _, _, n, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", tail[i:i + 22])
        f.seek(cd_off)
        cd = f.read(cd_size)
        p = 0
        for _ in range(n):
            fx = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
            if fx[0] != 0x02014B50:
                fail("bad central directory signature")
            nl, el, cl = fx[10], fx[11], fx[12]
            fname = cd[p + 46:p + 46 + nl].decode("utf-8")
            if fname == name:
                method, crc, csize, usize, lho = fx[4], fx[7], fx[8], fx[9], fx[16]
                f.seek(lho)
                lh = f.read(30)
                sig, _, _, _, _, _, _, _, _, lnl, lel = struct.unpack("<IHHHHHIIIHH", lh)
                if sig != 0x04034B50:
                    fail("bad local header signature")
                return method, crc, csize, usize, lho + 30 + lnl + lel
            p += 46 + nl + el + cl
    fail("member %s not found" % name)


def iter_lines(path, name):
    """Yield text lines (with endings) of an LZMA (method 14) zip member."""
    method, crc, csize, usize, data_off = find_member(path, name)
    if method != 14:
        fail("member method %d, expected 14 (LZMA)" % method)
    with open(path, "rb") as f:
        f.seek(data_off)
        _ver, psize = struct.unpack("<HH", f.read(4))
        props = f.read(psize)
        flt = lzma._decode_filter_properties(lzma.FILTER_LZMA1, props)
        dec = lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=[flt])
        remaining = csize - 4 - psize
        udec = codecs.getincrementaldecoder("utf-8")()
        got_crc = 0
        got_size = 0
        pending = ""
        while remaining > 0 and not dec.eof:
            chunk = f.read(min(1 << 20, remaining))
            if not chunk:
                fail("truncated member data")
            remaining -= len(chunk)
            out = dec.decompress(chunk)
            got_crc = zlib.crc32(out, got_crc)
            got_size += len(out)
            pending += udec.decode(out)
            if "\n" in pending:
                cut = pending.rfind("\n") + 1
                # split on "\n" only (str.splitlines would also cut at
                # U+2028, \x1c, ... inside unquoted fields)
                for line in pending[:cut - 1].split("\n"):
                    yield line + "\n"
                pending = pending[cut:]
        pending += udec.decode(b"", final=True)
        if pending:
            yield pending
    if got_size != usize or (got_crc & 0xFFFFFFFF) != crc:
        fail("member %s size/CRC mismatch (size %d vs %d)" % (name, got_size, usize))


def rederive(path, pins):
    """Return ({year: [amounts...]}, {year: empty_count}, data_rows, excluded_per_rule).

    Rows whose (UNIT_TYPE_DESCRIPTION, SUPP_UNIT_TYPE_DESCRIPTION) match a
    pins['exclude_units'] rule (sovereign Kyoto AAU / RMU) are counted and skipped
    before any AMOUNT check.
    """
    ncols = pins["notesd_columns"]
    rd = csv.reader(iter_lines(path, pins["notesd_member"]))
    hdr = next(rd)
    if hdr and hdr[0].startswith("\ufeff"):
        hdr[0] = hdr[0][1:]
    if len(hdr) != ncols:
        fail("header has %d columns" % len(hdr))
    ia = hdr.index(pins["amount_column"])
    idt = hdr.index(pins["date_column"])
    rules = pins.get("exclude_units", [])
    if rules:
        iut = hdr.index("UNIT_TYPE_DESCRIPTION")
        isu = hdr.index("SUPP_UNIT_TYPE_DESCRIPTION")
    excl = [0] * len(rules)
    date_re = re.compile(r"(\d{4})-\d\d-\d\d(?: \d\d:\d\d:\d\d)?")
    out, empty = {}, {}
    rows = 0
    for row in rd:
        rows += 1
        if len(row) != ncols:
            fail("row %d has %d fields" % (rows, len(row)))
        m = date_re.fullmatch(row[idt])
        if m is None:
            fail("row %d bad date" % rows)
        y = int(m.group(1))
        if not pins["year_min"] <= y <= pins["year_max"]:
            fail("row %d year %d out of range" % (rows, y))
        hit = False
        for k, rule in enumerate(rules):
            if row[iut] == rule["unit_type"] and \
                    ("supp_unit_type" not in rule or row[isu] == rule["supp_unit_type"]):
                excl[k] += 1
                hit = True
                break
        if hit:
            continue
        a = row[ia]
        if a == "":
            empty[y] = empty.get(y, 0) + 1
            continue
        if not (a.isascii() and a.isdigit()):
            fail("row %d AMOUNT not a decimal integer" % rows)
        v = int(a)
        if v > 0xFFFFFFFF:
            fail("row %d AMOUNT exceeds uint32" % rows)
        out.setdefault(y, []).append(v)
    return out, empty, rows, excl


def pack(vals):
    return struct.pack("<%dI" % len(vals), *vals)


def check_series(data_root, recipe_dir, pins, derived, empty, rows, excl):
    if rows != pins["notesd_data_lines"]:
        fail("re-derived %d rows, pinned %d" % (rows, pins["notesd_data_lines"]))
    want_ex = [r["expected_rows"] for r in pins.get("exclude_units", [])]
    if excl != want_ex:
        fail("excluded sovereign-unit rows %s != pinned %s" % (excl, want_ex))
    print("excluded sovereign Kyoto unit rows per rule: %s" % excl)
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        idx = [json.loads(line) for line in f if line.strip()]
    want_years = sorted(derived)
    if pins.get("expected_years") and want_years != pins["expected_years"]:
        fail("year set %s != pinned %s" % (want_years, pins["expected_years"]))
    if len(idx) != len(want_years):
        fail("index has %d rows, expected %d years" % (len(idx), len(want_years)))
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    expect_files = sorted("eutl_notesd_%d.bin" % y for y in want_years)
    if on_disk != expect_files:
        fail("sample files on disk differ from re-derived year set")
    total_vals = total_bytes = 0
    counts = []
    gt16 = 0
    for row, y in zip(sorted(idx, key=lambda r: r["sample_path"]), want_years):
        vals = derived[y]
        rel = "samples/%s/%s/eutl_notesd_%d.bin" % (DATASET_ID, SERIES_ID, y)
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
               "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
               "element_size_bytes": 4, "sample_size_bytes": 4 * len(vals),
               "value_count": len(vals), "year": y, "min": min(vals), "max": max(vals)}
        for k, v in exp.items():
            if row.get(k) != v:
                fail("index %s field %s=%r expected %r" % (rel, k, row.get(k), v))
        with open(os.path.join(data_root, rel), "rb") as f:
            blob = f.read()
        if blob != pack(vals):
            fail("sample bytes differ from re-derivation: %s" % rel)
        n = len(vals)
        distinct = len(set(vals))
        top = max(_counts(vals).values())
        if distinct < 2:
            fail("constant sample %s" % rel)
        if n >= 1000 and top / n >= 0.8:
            fail("sample %s single value fill %.3f >= 0.8" % (rel, top / n))
        gt16 += sum(1 for v in vals if v > 65535)
        counts.append(n)
        total_vals += n
        total_bytes += 4 * n
        print("ok year=%d values=%d empty_dropped=%d distinct=%d max=%d"
              % (y, n, empty.get(y, 0), distinct, max(vals)))
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else \
        (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if not (total_vals >= 10000 or total_bytes >= 100000):
        fail("aggregate floor not met")
    if median < 1000:
        fail("median sample %s values < 1000" % median)
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if gt16 / total_vals < 0.05:
        fail("fewer than 5%% of values above 65,535 (hollow uint32)")
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest lacks series %s" % SERIES_ID)
    s = ser[0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
             % (s["sample_count"], s["total_size_bytes"], len(counts), total_bytes))
    print("verify ok: samples=%d values=%d bytes=%d median=%s share_gt_65535=%.4f empty_dropped=%d"
          " excluded=%d"
          % (len(counts), total_vals, total_bytes, median, gt16 / total_vals,
             sum(empty.values()), sum(excl)))


def _counts(vals):
    c = {}
    for v in vals:
        c[v] = c.get(v, 0) + 1
    return c


def selftest():
    import zipfile
    head = '"ID","TRANSACTION_DATE","HOLDER","UNIT_TYPE_DESCRIPTION","SUPP_UNIT_TYPE_DESCRIPTION","AMOUNT"\n'
    body = ('"a","2015-01-02 10:00:00","x, \\"y\\"\nz","Non-Kyoto Unit","EUA",6193\n'
            '"b","2014-05-05 00:00:00","é","AAU - Assigned Amount Unit","converted",4294967295\n'
            '"c","2015-03-03 00:00:00","","CER","No supplementary unit type",\n'
            '"d","2015-04-04 00:00:00","q","CER","No supplementary unit type",0\n'
            '"e","2015-04-05 00:00:00","q","AAU - Assigned Amount Unit","No supplementary unit type",99999999999\n'
            '"f","2014-04-05 00:00:00","q","RMU - Removal Unit","No supplementary unit type",5\n')
    body = body.replace('\\"', '""')
    pins = {"notesd_columns": 6, "notesd_member": "m.csv", "amount_column": "AMOUNT",
            "date_column": "TRANSACTION_DATE", "year_min": 2004, "year_max": 2026,
            "exclude_units": [{"unit_type": "AAU - Assigned Amount Unit",
                               "supp_unit_type": "No supplementary unit type"},
                              {"unit_type": "RMU - Removal Unit"}]}
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "t.zip")
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_LZMA) as z:
            z.writestr("pad.txt", "x" * 1000)
            z.writestr("m.csv", (head + body * 3000).encode("utf-8"))
        d, e, rows, ex = rederive(zp, pins)
    assert rows == 18000, rows
    assert ex == [3000, 3000], ex
    assert d[2015][:2] == [6193, 0] and len(d[2015]) == 6000, d[2015][:4]
    assert d[2014][0] == 4294967295 and len(d[2014]) == 3000
    assert e == {2015: 3000}
    assert pack([1, 4294967295]) == b"\x01\0\0\0\xff\xff\xff\xff"
    print("verify selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root")
    ap.add_argument("--recipe-dir")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    selftest()
    if a.selftest:
        return
    with open(os.path.join(a.recipe_dir, "scripts", "pins.json"), encoding="utf-8") as f:
        pins = json.load(f)
    zp = os.path.join(a.data_root, "downloads", DATASET_ID, pins["zip_local_name"])
    if os.path.getsize(zp) != pins["zip_size"]:
        fail("zip size differs from pin")
    derived, empty, rows, excl = rederive(zp, pins)
    check_series(a.data_root, a.recipe_dir, pins, derived, empty, rows, excl)


if __name__ == "__main__":
    main()
