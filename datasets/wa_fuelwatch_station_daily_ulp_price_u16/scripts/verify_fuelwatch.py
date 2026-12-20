#!/usr/bin/env python3
"""Independent verifier for wa_fuelwatch_station_daily_ulp_price_u16.

Re-reads every pinned monthly CSV with csv.DictReader (columns by header name),
parses PUBLISH_DATE with datetime.strptime and PRODUCT_PRICE with integer string
arithmetic (no Decimal), rebuilds each station key's history with a different data
layout than build (parallel date/value arrays, explicit per-day grouping), applies
the same station rules, and then checks:
  * the set of indexed samples equals the rule-derived station set, in key order
  * every sample file is byte-identical to the re-derived uint16 LE vector
  * index fields (sizes, counts, sha256, min/max from the stored dtype, distinct,
    first/last date, gap runs) match
  * no sample is constant or has < 10 distinct values; no two samples byte-identical
    with identical dates; median >= 1000 values
  * manifest sample_count and total_size_bytes match the realized output
"""
import array
import csv
import hashlib
import json
import os
import re
import statistics
import struct
import sys
import tomllib
from datetime import datetime

DATASET_ID = "wa_fuelwatch_station_daily_ulp_price_u16"
SERIES_ID = "station_daily_ulp_price_tenth_cent_u16"
REQUIRED = ["PUBLISH_DATE", "PRODUCT_DESCRIPTION", "PRODUCT_PRICE", "ADDRESS", "LOCATION", "POSTCODE"]
MIN_HISTORY_DAYS = 365
MAX_CONFLICT_SHARE = 0.05
MIN_DISTINCT = 10
MIN_KEPT_MEDIAN = 1000

fails = []


def fail(msg):
    fails.append(msg)
    if len(fails) <= 30:
        print("FAIL:", msg)


def tenths(s):
    s = s.strip()
    if not s:
        return None
    whole, dot, frac = s.partition(".")
    ascii_digits = set("0123456789")
    if not whole or not set(whole) <= ascii_digits:
        return -1
    if dot and (not 1 <= len(frac) <= 2 or not set(frac) <= ascii_digits):
        return -1
    frac = (frac + "00")[:2]
    if frac[1] != "0":
        return -1
    return int(whole) * 10 + int(frac[0])


def day_ordinal(s):
    s = s.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt).date().toordinal()
        except ValueError:
            pass
    raise SystemExit("FATAL: unparsable date %r" % s)


def clean_key(*parts):
    return "|".join(re.sub(r"\s+", " ", p).strip().upper() for p in parts)


def main():
    repo = sys.argv[1]
    root = sys.argv[2]
    recipe = os.path.join(repo, "staging", DATASET_ID)
    if not os.path.isdir(recipe):
        recipe = os.path.join(repo, "datasets", DATASET_ID)
    dl = os.path.join(root, "downloads", DATASET_ID, "monthly")
    sources = sys.argv[3] if len(sys.argv) > 3 else os.path.join(recipe, "sources.tsv")
    with open(sources, newline="") as f:
        srcs = list(csv.DictReader(f, delimiter="\t"))
    if len(srcs) != 311:
        fail("sources.tsv has %d rows, expected 311" % len(srcs))

    dates = {}
    vals = {}
    for s in srcs:
        p = os.path.join(dl, s["file_name"])
        if os.path.getsize(p) != int(s["bytes"]):
            fail("size mismatch %s" % p)
        with open(p, encoding="latin-1", newline="") as f:
            rd = csv.reader(f)
            hdr = [h.strip().lstrip("\ufeff") for h in next(rd)]
            dr = csv.DictReader(f, fieldnames=hdr, restkey="_extra", restval=None)
            for row in dr:
                if any(row.get(c) is None for c in REQUIRED):
                    continue  # blank or short row (counted by build)
                if (row["PRODUCT_DESCRIPTION"] or "").strip() != "ULP":
                    continue
                t = tenths(row["PRODUCT_PRICE"] or "")
                if t is None or t <= 0:
                    continue
                k = clean_key(row["ADDRESS"], row["LOCATION"], row["POSTCODE"])
                if k not in dates:
                    dates[k] = array.array("i")
                    vals[k] = array.array("H")
                dates[k].append(day_ordinal(row["PUBLISH_DATE"]))
                vals[k].append(t)

    expected = []
    for k in sorted(dates):
        order = sorted(range(len(dates[k])), key=lambda i: (dates[k][i], vals[k][i]))
        per_day = {}
        for i in order:
            per_day.setdefault(dates[k][i], set()).add(vals[k][i])
        good = [(o, next(iter(v))) for o, v in sorted(per_day.items()) if len(v) == 1]
        conflict = len(per_day) - len(good)
        if conflict > MAX_CONFLICT_SHARE * len(per_day):
            continue
        if len(good) < MIN_HISTORY_DAYS:
            continue
        if len({v for _, v in good}) < MIN_DISTINCT:
            continue
        expected.append((k, good))
    seen = set()
    exp2 = []
    for k, good in expected:
        sig = (tuple(good))
        if sig in seen:
            continue
        seen.add(sig)
        exp2.append((k, good))

    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) as f:
        idx = [json.loads(line) for line in f if line.strip()]
    if [r["station_key"] for r in idx] != [k for k, _ in exp2]:
        fail("indexed station set/order differs from re-derived (index %d, expected %d)" % (len(idx), len(exp2)))
    shas = set()
    total = 0
    lengths = []
    for r, (k, good) in zip(idx, exp2):
        if r["station_key"] != k:
            continue
        want = struct.pack("<%dH" % len(good), *[v for _, v in good])
        path = os.path.join(root, r["sample_path"])
        with open(path, "rb") as f:
            got = f.read()
        if got != want:
            fail("sample bytes differ %s" % r["sample_path"])
            continue
        stored = array.array("H")
        stored.frombytes(got)
        if sys.byteorder == "big":
            stored.byteswap()
        exp_fields = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(got), "value_count": len(stored),
            "min": min(stored), "max": max(stored), "distinct": len(set(stored)),
            "sha256": hashlib.sha256(got).hexdigest(),
            "first_date": datetime.fromordinal(good[0][0]).date().isoformat(),
            "last_date": datetime.fromordinal(good[-1][0]).date().isoformat(),
            "span_days": good[-1][0] - good[0][0] + 1,
            "gap_runs": sum(1 for a, b in zip(good, good[1:]) if b[0] - a[0] != 1),
        }
        for fk, fv in exp_fields.items():
            if r.get(fk) != fv:
                fail("%s field %s index=%r expected=%r" % (r["sample_path"], fk, r.get(fk), fv))
        if len(set(stored)) < MIN_DISTINCT or min(stored) == max(stored):
            fail("degenerate sample %s" % r["sample_path"])
        if r["sha256"] in shas:
            fail("byte-identical sample %s" % r["sample_path"])
        shas.add(r["sha256"])
        total += len(got)
        lengths.append(len(stored))
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    if len(on_disk) != len(idx):
        fail("sample dir has %d files, index %d rows" % (len(on_disk), len(idx)))
    med = statistics.median(lengths) if lengths else 0
    if med < MIN_KEPT_MEDIAN:
        fail("median sample length %s < %d" % (med, MIN_KEPT_MEDIAN))

    with open(os.path.join(recipe, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series mismatch")
    else:
        if prim[0]["sample_count"] != len(idx):
            fail("manifest sample_count %d != %d" % (prim[0]["sample_count"], len(idx)))
        if prim[0]["total_size_bytes"] != total:
            fail("manifest total_size_bytes %d != %d" % (prim[0]["total_size_bytes"], total))
    print("verify: samples=%d values=%d bytes=%d median=%s min=%s max=%s failures=%d"
          % (len(idx), total // 2, total, med, min(lengths) if lengths else 0,
             max(lengths) if lengths else 0, len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
