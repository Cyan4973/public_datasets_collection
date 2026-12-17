#!/usr/bin/env python3
"""Independent verifier for ukceh_cosmos_uk_tdt_soil_vwc_30min_i16.

Re-parses every downloaded ZIP with csv + decimal.Decimal (a code path
separate from cosmos_tdt.py's string arithmetic), re-derives the inclusion
decision of every probe-year, and compares samples byte-for-byte with the
index and the manifest.
"""
import csv
import hashlib
import io
import json
import os
import re
import struct
import sys
import tomllib
import zipfile
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

DATASET_ID = "ukceh_cosmos_uk_tdt_soil_vwc_30min_i16"
SERIES_ID = "tdt_vwc_i16"
N_PROBES = 10
REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind",
                  "bit_width", "endianness", "element_size_bytes",
                  "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL: " + msg)
    sys.exit(1)


def year_slots(y):
    leap = (y % 4 == 0 and y % 100 != 0) or y % 400 == 0
    return (366 if leap else 365) * 48


def main(data_root, recipe_dir):
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    with open(os.path.join(dl, "download_plan.tsv"), newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    with open(os.path.join(recipe_dir, "sites_20261216.tsv"), newline="") as fh:
        pinned = [r["site_id"] for r in csv.DictReader(fh, delimiter="\t")]
    if [p["site_id"] for p in plan] != pinned:
        fail("download plan sites differ from pinned site list")

    expected = {}          # sample_path -> bytes
    decisions = Counter()
    for p in plan:
        zpath = os.path.join(dl, p["file"])
        raw = open(zpath, "rb").read()
        if hashlib.sha256(raw).hexdigest() != p["zip_sha256"] or len(raw) != int(p["bytes"]):
            fail("zip checksum/size mismatch for %s" % p["site_id"])
        if p["status"] != "data":
            continue
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            (member,) = zf.namelist()
            text = zf.read(member).decode("utf-8")
        body = text.split("\n", 1)[1]
        if hashlib.sha256(body.encode("utf-8")).hexdigest() != p["content_sha256"]:
            fail("content checksum mismatch for %s" % p["site_id"])
        reader = csv.reader(io.StringIO(text))
        head = [next(reader) for _ in range(8)]
        if head[1] != ["site-id", p["site_id"]]:
            fail("site-id mismatch in %s" % member)
        pids = head[5][1:]
        if pids != ["tdt%d_vwc" % i for i in range(1, N_PROBES + 1)]:
            fail("parameter ids in %s" % member)
        if any(u != "%" for u in head[7][1:]):
            fail("units in %s" % member)
        series = defaultdict(list)
        last_ts = ""
        for row in reader:
            if not row:
                continue
            ts = row[0]
            if ts <= last_ts:
                fail("timestamps not increasing in %s at %s" % (member, ts))
            last_ts = ts
            year = int(ts[:4])
            if not 2013 <= year <= 2025:
                fail("timestamp outside 2013-2025 in %s: %s" % (member, ts))
            for j, cell in enumerate(row[1:]):
                if cell.strip() == "":
                    continue
                series[(j, year)].append(cell)
        for (j, year), cells in sorted(series.items()):
            nslots = year_slots(year)
            decision = "kept"
            vals = []
            for c in cells:
                try:
                    d = Decimal(c)
                except InvalidOperation:
                    fail("bad number %r in %s" % (c, member))
                if d.as_tuple().exponent < -2:
                    fail("more than 2 decimals: %r in %s" % (c, member))
                if d < 0 or d > 100:
                    decision = "out_of_range"
                    break
                vals.append(int(d * 100))
            if decision == "kept":
                if 2 * len(vals) < nslots:
                    decision = "low_coverage"
                else:
                    cnt = Counter(vals)
                    if len(cnt) < 2:
                        decision = "constant"
                    elif cnt.most_common(1)[0][1] * 5 > 4 * len(vals):
                        decision = "mode_share_gt_0.8"
            decisions[decision] += 1
            if decision == "kept":
                rel = "samples/%s/%s/%s_tdt%02d_%d.bin" % (DATASET_ID, SERIES_ID, p["site_id"], j + 1, year)
                expected[rel] = struct.pack("<%dh" % len(vals), *vals)

    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(index_path)]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample paths in index")
    if set(by_path) != set(expected):
        fail("index/sample set differs from re-derivation: extra=%d missing=%d"
             % (len(set(by_path) - set(expected)), len(set(expected) - set(by_path))))
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, n)
               for n in os.listdir(os.path.join(data_root, "samples", DATASET_ID, SERIES_ID))}
    if on_disk != set(expected):
        fail("stray or missing files in sample directory")
    seen_hash = {}
    total_bytes = total_vals = 0
    sizes = []
    for rel, want in sorted(expected.items()):
        r = by_path[rel]
        for k in REQUIRED_INDEX:
            if k not in r:
                fail("index row missing %s: %s" % (k, rel))
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"],
                r["endianness"], r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail("index type fields wrong for %s" % rel)
        got = open(os.path.join(data_root, rel), "rb").read()
        if got != want:
            fail("sample bytes differ from re-derivation: %s" % rel)
        n = len(want) // 2
        if r["sample_size_bytes"] != len(want) or r["value_count"] != n:
            fail("index size/count wrong for %s" % rel)
        vals = struct.unpack("<%dh" % n, want)
        if r["min"] != min(vals) or r["max"] != max(vals):
            fail("index min/max wrong for %s" % rel)
        if r["valid_count"] != n or r["missing_count"] != r["slots_in_year"] - n \
                or r["slots_in_year"] != year_slots(r["year"]):
            fail("index missing-count bookkeeping wrong for %s" % rel)
        if min(vals) < 0 or max(vals) > 10000 or len(set(vals)) < 2:
            fail("degenerate or out-of-range sample %s" % rel)
        h = hashlib.sha256(want).hexdigest()
        if r.get("sha256") != h:
            fail("index sha256 wrong for %s" % rel)
        if h in seen_hash:
            fail("duplicate sample content: %s == %s" % (rel, seen_hash[h]))
        seen_hash[h] = rel
        total_bytes += len(want)
        total_vals += n
        sizes.append(n)
    sizes.sort()
    median = sizes[len(sizes) // 2] if sizes else 0
    if total_vals < 10000 or median < 1000:
        fail("below floor: values=%d median=%d" % (total_vals, median))

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must have exactly one primary series %s" % SERIES_ID)
    if prim[0]["sample_count"] != len(expected) or prim[0]["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes (%s/%s) != realized (%d/%d)"
             % (prim[0]["sample_count"], prim[0]["total_size_bytes"], len(expected), total_bytes))

    sites = {r["site_id"] for r in rows}
    years = sorted({r["year"] for r in rows})
    depth_counts = Counter(r["depth_cm"] for r in rows)
    print("verify ok samples=%d values=%d bytes=%d median_values=%d sites=%d years=%s..%s "
          "depths_cm=%s decisions=%s"
          % (len(expected), total_vals, total_bytes, median, len(sites),
             years[0], years[-1], dict(sorted(depth_counts.items())), dict(sorted(decisions.items()))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
