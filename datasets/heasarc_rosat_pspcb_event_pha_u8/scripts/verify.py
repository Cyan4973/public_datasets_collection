#!/usr/bin/env python3
"""Independently re-derive every PHA sample from the local ROSAT bas files.

Deliberately does not import rosat_fits.py, check_payload.py or the gzip CLI:
decompression uses the pure-Python LZW decoder (unlzw.py), FITS headers are
read by a separate card reader, HDU checksums are recomputed by summing
32-bit words with end-around carry, and the event table is unpacked row by
row with a struct format derived from TFORMn. Also checks the index rows,
manifest totals, scope (instrument, dates, distinct sequences) and
degeneracy.
"""

import argparse
import collections
import csv
import datetime
import hashlib
import json
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from unlzw import unlzw  # noqa: E402

DATASET_ID = "heasarc_rosat_pspcb_event_pha_u8"
SERIES_ID = "rosat_pspcb_stdevt_pha_u8"
EXPECTED_FILES = 393
CUTOVER = datetime.date(1991, 10, 14)
STRUCT_CODES = {"I": "h", "J": "i", "K": "q", "E": "f", "D": "d", "B": "B"}
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    raise SystemExit("VERIFY FAILED: %s" % msg)


def headers(buf):
    """Yield (cards, header_start, data_start, data_len, next_hdu) per HDU."""
    pos = 0
    while pos < len(buf):
        cards = {}
        p = pos
        while True:
            if p + 80 > len(buf):
                fail("truncated FITS header")
            card = buf[p:p + 80].decode("ascii")
            p += 80
            if card.startswith("END") and not card[3:].strip():
                break
            if card[8:10] != "= ":
                continue
            key = card[:8].strip()
            value = card[10:]
            if value.lstrip().startswith("'"):
                v = value.lstrip()[1:]
                v = v[:v.index("'")].rstrip()
            else:
                v = value.split("/")[0].strip()
            cards.setdefault(key, v)
        data_start = (p + 2879) // 2880 * 2880
        nax = int(cards["NAXIS"])
        dlen = 0
        if nax:
            dlen = abs(int(cards["BITPIX"])) // 8
            for k in range(nax):
                dlen *= int(cards["NAXIS%d" % (k + 1)])
            dlen += int(cards.get("PCOUNT", 0))
        nxt = data_start + (dlen + 2879) // 2880 * 2880
        yield cards, pos, data_start, dlen, nxt
        pos = nxt


def ones_sum_ok(chunk):
    total = 0
    for (w,) in struct.iter_unpack(">I", chunk):
        total += w
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total == 0xFFFFFFFF


def derive(path, src):
    raw = open(path, "rb").read()
    if raw[:2] != b"\x1f\x9d":
        fail("%s lacks 1f9d magic" % path)
    buf = unlzw(raw)
    if len(buf) % 2880:
        fail("%s decompressed length not a multiple of 2880" % path)
    hdus = list(headers(buf))
    if hdus[-1][4] != len(buf):
        fail("%s HDU chain does not end at file end" % path)
    for cards, start, dstart, dlen, nxt in hdus:
        if not ones_sum_ok(buf[start:nxt]):
            fail("%s checksum failure in %s" % (path, cards.get("EXTNAME", "PRIMARY")))
    prim = hdus[0][0]
    for k, v in (("TELESCOP", "ROSAT"), ("INSTRUME", "PSPCB"), ("OBS_MODE", "POINTING"),
                 ("FILTER", "NONE"), ("SETUPID", "NOMINAL")):
        if prim.get(k) != v:
            fail("%s primary %s=%r" % (path, k, prim.get(k)))
    dd, mm, yy = (int(x) for x in prim["DATE-OBS"].split("/"))
    date = datetime.date(1900 + yy, mm, dd)
    if date <= CUTOVER or date.isoformat() != src["date_obs"]:
        fail("%s DATE-OBS %s (cutover %s, pinned %s)" % (path, date, CUTOVER, src["date_obs"]))
    if int(prim["ROR_NUM"]) != int(src["ror"]):
        fail("%s ROR_NUM mismatch" % path)
    evts = [h for h in hdus if h[0].get("EXTNAME") == "STDEVT"]
    if len(evts) != 1:
        fail("%s has %d STDEVT extensions" % (path, len(evts)))
    cards, start, dstart, dlen, nxt = evts[0]
    nf = int(cards["TFIELDS"])
    fmt = ">"
    names = []
    for k in range(1, nf + 1):
        tform = cards["TFORM%d" % k].strip()
        rep = tform[:-1] or "1"
        fmt += rep + STRUCT_CODES[tform[-1]]
        names.append(cards["TTYPE%d" % k].strip())
    row = struct.Struct(fmt)
    if row.size != int(cards["NAXIS1"]):
        fail("%s row struct size %d != NAXIS1" % (path, row.size))
    ip = names.index("PHA")
    it = names.index("TIME")
    if cards["TFORM%d" % (ip + 1)].strip() != "1I":
        fail("%s PHA TFORM" % path)
    if (cards.get("TLMIN%d" % (ip + 1)), cards.get("TLMAX%d" % (ip + 1))) != ("1", "256"):
        fail("%s PHA TLMIN/TLMAX" % path)
    if any(("%s%d" % (k, ip + 1)) in cards for k in ("TZERO", "TSCAL", "TNULL")):
        fail("%s PHA scaling keywords present" % path)
    n = int(cards["NAXIS2"])
    if n != int(src["nevents"]) or n < 1000:
        fail("%s NAXIS2 %d vs pinned %s" % (path, n, src["nevents"]))
    out = bytearray(n)
    dec = 0
    prev = None
    for i, rec in enumerate(row.iter_unpack(buf[dstart:dstart + n * row.size])):
        v = rec[ip]
        if not 1 <= v <= 256:
            fail("%s PHA %d outside 1..256 at row %d" % (path, v, i))
        out[i] = v - 1
        t = rec[it]
        if prev is not None and t < prev:
            dec += 1
        prev = t
    return bytes(out), dec, date


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    manifest = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml")).read())
    series = {s["id"]: s for s in manifest["series"]}[SERIES_ID]
    sources = {r["seq"]: r for r in csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv")), delimiter="\t")}
    if len(sources) != EXPECTED_FILES:
        fail("sources.tsv has %d rows" % len(sources))
    if len({r["ror"] for r in sources.values()}) != len(sources):
        fail("sources.tsv repeats a ROR number")
    downloads = os.path.join(a.data_dir, "downloads", DATASET_ID)
    plan = {r["filename"]: r for r in csv.DictReader(open(os.path.join(downloads, "download_plan.tsv")), delimiter="\t")}
    rows = [json.loads(l) for l in open(os.path.join(a.data_dir, "index", DATASET_ID, "samples.jsonl"))]
    if len(rows) != EXPECTED_FILES:
        fail("index has %d rows" % len(rows))
    sample_dir = os.path.join(a.data_dir, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted("%s.bin" % s for s in sources):
        fail("sample directory contents differ from sources.tsv")
    hist = collections.Counter()
    digests = set()
    total = 0
    years = collections.Counter()
    seen_seq = set()
    dec_files = 0
    for r in rows:
        missing = INDEX_KEYS - set(r)
        if missing:
            fail("index row lacks %s" % sorted(missing))
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail("index row type fields wrong: %s" % r["sample_path"])
        seq = r["sequence"]
        if seq in seen_seq or seq not in sources:
            fail("unexpected or repeated sequence %s" % seq)
        seen_seq.add(seq)
        src = sources[seq]
        if r["sample_path"] != "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, seq):
            fail("sample_path %s" % r["sample_path"])
        zpath = os.path.join(downloads, "bas", src["filename"])
        h = hashlib.sha256(open(zpath, "rb").read()).hexdigest()
        if h != plan[src["filename"]]["sha256"]:
            fail("%s SHA-256 differs from download plan" % src["filename"])
        expect, dec, date = derive(zpath, src)
        got = open(os.path.join(a.data_dir, r["sample_path"]), "rb").read()
        if got != expect:
            fail("%s does not match re-derived PHA-1 column" % r["sample_path"])
        if r["value_count"] != len(got) or r["sample_size_bytes"] != len(got):
            fail("%s size fields wrong" % r["sample_path"])
        c = collections.Counter(got)
        mode_share = c.most_common(1)[0][1] / len(got)
        if len(c) < 20 or mode_share > 0.5:
            fail("%s degenerate: %d distinct, mode share %.3f" % (seq, len(c), mode_share))
        if (r["min_value"], r["max_value"], r["distinct_values"]) != (min(c), max(c), len(c)):
            fail("%s min/max/distinct index fields wrong" % seq)
        d = hashlib.sha256(got).hexdigest()
        if d in digests:
            fail("duplicate PHA stream %s" % seq)
        digests.add(d)
        hist.update(c)
        total += len(got)
        years[date.year] += 1
        dec_files += 1 if dec else 0
        if r["time_decreases"] != dec:
            fail("%s time_decreases index field wrong" % seq)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes (%s/%s) do not match realized %d/%d" % (
            series["sample_count"], series["total_size_bytes"], len(rows), total))
    sizes = sorted(r["value_count"] for r in rows)
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1,000 values")
    if len(hist) < 200:
        fail("aggregate PHA-1 alphabet only %d values" % len(hist))
    if len(years) < 3:
        fail("year coverage too narrow: %s" % dict(years))
    print(json.dumps({"verified_samples": len(rows), "total_values": total,
                      "median_values": sizes[len(sizes) // 2], "aggregate_distinct": len(hist),
                      "aggregate_min": min(hist), "aggregate_max": max(hist),
                      "years": dict(sorted(years.items())), "files_with_time_decreases": dec_files}))


if __name__ == "__main__":
    main()
