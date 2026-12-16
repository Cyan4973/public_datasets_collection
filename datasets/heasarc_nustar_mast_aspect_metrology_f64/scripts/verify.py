#!/usr/bin/env python3
"""Independently verify the NuSTAR mast-aspect float64 samples.

Does not import the build helpers: re-decodes every pinned local
nu<obsid>_mast.fits.gz with its own gzip + FITS header walk, re-derives the
three columns, and checks that each sample file is the bit-exact
little-endian copy. Also checks the index fields, manifest totals, floors,
the 0.25 s cadence rule, the fixed layout (T_FBOB_z constant, Q_FBOB_x/y
zero, which is why those columns are not emitted) and rejects constant,
low-cardinality, duplicate or cross-series-identical outputs.
"""

import argparse
import collections
import csv
import gzip
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DS = "heasarc_nustar_mast_aspect_metrology_f64"
SERIES = {"mast_t_fbob_x_mm_f64": 1, "mast_t_fbob_y_mm_f64": 2, "mast_q_fbob_z_f64": 6}
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def header_cards(buf, off):
    cards = {}
    while True:
        blk = buf[off:off + 2880]
        if len(blk) < 2880:
            fail("truncated FITS header")
        off += 2880
        for i in range(0, 2880, 80):
            card = blk[i:i + 80].decode("ascii", "replace")
            if card.startswith("END") and card[3:].strip() == "":
                return cards, off
            if card[8:10] == "= ":
                v = card[10:].strip()
                if v.startswith("'"):
                    v = v[1:v.index("'", 1)].strip()
                else:
                    v = v.split("/")[0].strip()
                cards[card[:8].strip()] = v


def decode(path):
    buf = gzip.decompress(open(path, "rb").read())
    off = 0
    while off < len(buf):
        cards, doff = header_cards(buf, off)
        naxis = int(cards.get("NAXIS", 0))
        size = 0
        if naxis:
            size = abs(int(cards["BITPIX"])) // 8
            for i in range(1, naxis + 1):
                size *= int(cards["NAXIS%d" % i])
            size += int(cards.get("PCOUNT", 0))
        if cards.get("EXTNAME") == "MAST_ASPECT":
            if (cards.get("NAXIS1"), cards.get("TTYPE1"), cards.get("TFORM2"), cards.get("TFORM3")) != ("64", "TIME", "3D", "4D"):
                fail("%s: unexpected MAST_ASPECT layout" % path)
            n = int(cards["NAXIS2"])
            raw = buf[doff:doff + 64 * n]
            if len(raw) != 64 * n:
                fail("%s: truncated table" % path)
            # Words are big-endian doubles; slice word k of every 64-byte row.
            cols = []
            for k in range(8):
                be = b"".join(raw[r * 64 + 8 * k:r * 64 + 8 * k + 8] for r in range(n))
                cols.append(be)
            return cards, n, cols
        off = doff + (size + 2879) // 2880 * 2880
    fail("%s: no MAST_ASPECT" % path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    man = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml")).read())
    sources = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv")), delimiter="\t"))
    idx_path = os.path.join(a.data_dir, "index", DS, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path)]
    by_key = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail("index row missing %s" % k)
        if r["dataset_id"] != DS or r["series_id"] not in SERIES:
            fail("bad index row %s" % r)
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"], r.get("float_format")) != ("float", 64, "little", 8, "ieee754"):
            fail("bad type fields %s" % r["sample_path"])
        key = (r["series_id"], r["obsid"])
        if key in by_key:
            fail("duplicate index row %s" % (key,))
        by_key[key] = r
    if len(by_key) != len(SERIES) * len(sources):
        fail("index has %d rows, expected %d" % (len(by_key), len(SERIES) * len(sources)))
    totals = collections.defaultdict(lambda: [0, 0])
    digests = {}
    sizes = collections.defaultdict(list)
    t_ok = 0
    for src in sorted(sources, key=lambda s: s["obsid"]):
        obsid = src["obsid"]
        path = os.path.join(a.data_dir, "downloads", DS, "mast", "nu%s_mast.fits.gz" % obsid)
        cards, n, cols = decode(path)
        if n != int(src["naxis2"]) or cards.get("OBS_ID") != obsid:
            fail("%s: NAXIS2/OBS_ID mismatch" % obsid)
        t = struct.unpack(">%dd" % n, cols[0])
        steps = [t[i + 1] - t[i] for i in range(n - 1)]
        if min(steps) <= 0:
            fail("%s: non-increasing TIME" % obsid)
        on = sum(1 for d in steps if abs(d - 0.25) <= 1e-3)
        if on < 0.99 * (n - 1):
            fail("%s: cadence rule violated (%d/%d at 0.25 s)" % (obsid, on, n - 1))
        t_ok += 1
        tz = set(struct.unpack(">%dd" % n, cols[3]))
        if tz != {10545.8768}:
            fail("%s: T_FBOB_z not constant" % obsid)
        if set(struct.unpack(">%dd" % n, cols[4])) != {0.0} or set(struct.unpack(">%dd" % n, cols[5])) != {0.0}:
            fail("%s: Q_FBOB_x/y not zero" % obsid)
        derived = {}
        for sid, k in SERIES.items():
            vals = struct.unpack(">%dd" % n, cols[k])
            le = struct.pack("<%dd" % n, *vals)
            r = by_key[(sid, obsid)]
            sp = os.path.join(a.data_dir, r["sample_path"])
            data = open(sp, "rb").read()
            if data != le:
                fail("%s: sample bytes differ from re-derived column" % sp)
            if r["value_count"] != n or r["sample_size_bytes"] != 8 * n or os.path.getsize(sp) != 8 * n:
                fail("%s: size fields wrong" % sp)
            if any(not math.isfinite(v) for v in vals):
                fail("%s: non-finite value" % sp)
            cnt = collections.Counter(vals)
            if len(cnt) < 1000 or cnt.most_common(1)[0][1] > 0.2 * n:
                fail("%s: degenerate (distinct=%d)" % (sp, len(cnt)))
            if r["min_value"] != min(vals) or r["max_value"] != max(vals):
                fail("%s: min/max fields differ from stored values" % sp)
            h = hashlib.sha256(data).hexdigest()
            if r["sha256"] != h or h in digests:
                fail("%s: sha mismatch or duplicate of %s" % (sp, digests.get(h)))
            digests[h] = sp
            derived[sid] = vals
            totals[sid][0] += 1
            totals[sid][1] += 8 * n
            sizes[sid].append(n)
        if derived["mast_t_fbob_x_mm_f64"] == derived["mast_q_fbob_z_f64"]:
            fail("%s: x and qz identical" % obsid)
        x = derived["mast_t_fbob_x_mm_f64"]
        y = derived["mast_t_fbob_y_mm_f64"]
        if not (-20 < min(x) and max(x) < 20 and 140 < min(y) and max(y) < 180):
            fail("%s: T_FBOB out of physical range" % obsid)
    for s in man["series"]:
        sid = s["id"]
        if s.get("role") != "primary" or sid not in SERIES:
            fail("unexpected manifest series %s" % sid)
        if s["sample_count"] != totals[sid][0] or s["total_size_bytes"] != totals[sid][1]:
            fail("%s: manifest totals %s/%s != realized %s" % (sid, s["sample_count"], s["total_size_bytes"], totals[sid]))
        for k in ("representation_class", "natural_record_kind", "source_format", "source_field"):
            if not s.get(k):
                fail("%s: manifest lacks %s" % (sid, k))
        sz = sorted(sizes[sid])
        if sz[len(sz) // 2] < 1000:
            fail("%s: median sample below 1,000 values" % sid)
    total_vals = sum(v[1] for v in totals.values()) // 8
    print(json.dumps({"verified_files": t_ok, "series": {k: {"samples": v[0], "bytes": v[1]} for k, v in totals.items()},
                      "primary_values": total_vals, "primary_bytes": total_vals * 8}))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
