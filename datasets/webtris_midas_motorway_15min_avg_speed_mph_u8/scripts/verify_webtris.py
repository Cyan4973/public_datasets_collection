#!/usr/bin/env python3
"""Independent verifier for webtris_midas_motorway_15min_avg_speed_mph_u8.

Re-derives every sample from the local gzip payloads through a separate code
path (pairs-hook JSON decode, calendar template rebuilt from ordinals, own
missing-value filter), then checks the sample bytes, the index, the keep/skip
decision for every pinned site, floors, degeneracy and manifest scope.
"""
import argparse
import collections
import datetime
import gzip
import hashlib
import json
import os
import re
import sys
import tomllib

DATASET_ID = "webtris_midas_motorway_15min_avg_speed_mph_u8"
SERIES_ID = "avg_speed_mph_u8"
ROWS = 35040
MIN_FRAC = 0.95
DIGITS = re.compile(r"[0-9]+")


def fail(msg):
    print("VERIFY FAIL: " + msg)
    sys.exit(1)


def template():
    # Rebuilt from ordinals: all 366 days of 2024 minus 2024-02-25, DST
    # spring-forward day without intervals 4..7, fall-back day with 4..7 doubled.
    o0 = datetime.date(2024, 1, 1).toordinal()
    skip = datetime.date(2024, 2, 25).toordinal()
    spring = datetime.date(2024, 3, 31).toordinal()
    autumn = datetime.date(2024, 10, 27).toordinal()
    out = []
    for o in range(o0, o0 + 366):
        if o == skip:
            continue
        day = datetime.date.fromordinal(o).strftime("%Y-%m-%dT00:00:00")
        for i in range(96):
            if o == spring and 4 <= i <= 7:
                continue
            out.append((day, i))
            if o == autumn and 4 <= i <= 7:
                out.append((day, i))
    return out


def derive(path, name, tmpl):
    raw = open(path, "rb").read()
    if raw[:2] != b"\x1f\x8b":
        fail("%s not gzip" % path)
    with gzip.open(path, "rb") as g:
        body = g.read()
    doc = json.loads(body.decode("utf-8"), object_pairs_hook=collections.OrderedDict)
    hdr = doc["Header"]
    if hdr["row_count"] != ROWS or hdr["start_date"] != "01012024" or hdr["end_date"] != "31122024":
        fail("%s header %r" % (path, dict(hdr)))
    rows = doc["Rows"]
    if len(rows) != ROWS or len(tmpl) != ROWS:
        fail("%s row count %d" % (path, len(rows)))
    out = bytearray()
    blank = zv = 0
    bad = None
    for r, (day, iv) in zip(rows, tmpl):
        if r["Site Name"] != name or r["Report Date"] != day or int(r["Time Interval"]) != iv:
            fail("%s order/site mismatch at %r" % (path, (day, iv)))
        a = r["Avg mph"]
        if len(a) == 0:
            blank += 1
        elif r["Total Volume"] == "0":
            zv += 1
        elif bad is None:
            if DIGITS.fullmatch(a) is None or int(a) > 255:
                bad = a
            else:
                out.append(int(a))
    return raw, bytes(out), blank, zv, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sites", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    tmpl = template()

    with open(a.sites) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        sites = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in f if l.strip()]
    ids = [s["site_id"] for s in sites]
    if len(set(ids)) != len(ids):
        fail("duplicate site ids in sites.tsv")
    names = [s["site_name"] for s in sites]
    if len(set(names)) != len(names):
        fail("duplicate site names in sites.tsv")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_site = {}
    for r in index:
        if r["site_id"] in by_site:
            fail("duplicate index row for site %s" % r["site_id"])
        by_site[r["site_id"]] = r

    expect_kept = []
    for s in sites:
        sid, name = s["site_id"], s["site_name"]
        p = os.path.join(root, "downloads", DATASET_ID, "site_%s_2024_daily.json.gz" % sid)
        if not os.path.exists(p):
            if sid in by_site:
                fail("site %s indexed but payload absent" % sid)
            continue
        raw, data, blank, zv, bad = derive(p, name, tmpl)
        keep = bad is None and len(data) >= MIN_FRAC * ROWS and len(set(data)) >= 10
        if not keep:
            if sid in by_site:
                fail("site %s should have been skipped" % sid)
            continue
        expect_kept.append(sid)
        r = by_site.get(sid)
        if r is None:
            fail("site %s qualifies but is not indexed" % sid)
        sp = os.path.join(root, r["sample_path"])
        got = open(sp, "rb").read()
        if got != data:
            fail("site %s sample bytes differ from independent derivation" % sid)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(data), "value_count": len(data),
            "site_name": name, "blank_dropped": blank, "zero_volume_dropped": zv,
            "min": min(data), "max": max(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_payload_sha256": hashlib.sha256(raw).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail("site %s index field %s=%r expected %r" % (sid, k, r.get(k), v))
        if blank + zv + len(data) != ROWS:
            fail("site %s accounting %d+%d+%d != %d" % (sid, blank, zv, len(data), ROWS))
        if r["sample_path"] != "samples/%s/%s/site_%s.u8" % (DATASET_ID, SERIES_ID, sid):
            fail("site %s unexpected sample_path %s" % (sid, r["sample_path"]))

    if sorted(expect_kept) != sorted(by_site):
        fail("index site set differs from independently derived kept set")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir) if f.endswith(".u8"))
    if on_disk != sorted("site_%s.u8" % s for s in expect_kept):
        fail("stray or missing sample files in %s" % sdir)

    n = len(index)
    sizes = sorted(r["value_count"] for r in index)
    total_vals = sum(sizes)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    median = sizes[n // 2] if n % 2 else (sizes[n // 2 - 1] + sizes[n // 2]) / 2
    if n < 20:
        fail("only %d samples" % n)
    if total_vals < 10000 or median < 1000:
        fail("below floor total=%d median=%s" % (total_vals, median))
    hist = collections.Counter()
    for r in index:
        hist.update(open(os.path.join(root, r["sample_path"]), "rb").read())
    top_share = hist.most_common(1)[0][1] / total_vals
    if len(hist) < 40 or top_share > 0.5:
        fail("degenerate aggregate distribution distinct=%d top_share=%.3f" % (len(hist), top_share))

    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series %s" % SERIES_ID)
    if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total_bytes:
        fail("manifest scope sample_count=%r total_size_bytes=%r but realized %d / %d"
             % (prim[0]["sample_count"], prim[0]["total_size_bytes"], n, total_bytes))
    motorways = len(set(r["motorway"] for r in index))
    print("verify ok samples=%d values=%d bytes=%d median=%s distinct=%d top_share=%.3f motorways=%d"
          % (n, total_vals, total_bytes, median, len(hist), top_share, motorways))


if __name__ == "__main__":
    main()
