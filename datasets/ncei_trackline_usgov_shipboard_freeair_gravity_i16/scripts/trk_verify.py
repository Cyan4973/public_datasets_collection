#!/usr/bin/env python3
"""Independent verification of the MGD77T FREEAIR int16 samples.

Re-decodes every pinned cruise with a separate parser (decimal.Decimal on the
FREEAIR column located by header name), re-applies the same cruise screens
as the build (same thresholds, separately implemented), and checks that the
kept set, every sample's bytes, the index fields and the manifest totals agree.
Rejects constant or degenerate samples.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import statistics
import tomllib
from collections import Counter
from decimal import Decimal, InvalidOperation

DATASET_ID = "ncei_trackline_usgov_shipboard_freeair_gravity_i16"
SERIES_ID = "freeair_anomaly_tenth_mgal_i16"
REQ_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count")

errors = []


def err(msg):
    errors.append(msg)
    print("ERROR", msg)


def decode(path, sid):
    raw = open(path, "rb").read().decode("latin-1").replace("\r\n", "\n").replace("\r", "\n")
    lines = [l for l in raw.split("\n") if l != ""]
    header = lines[0].split("\t")
    if header[0] != "SURVEY_ID" or header.count("FREEAIR") != 1:
        return "parse", None
    col = header.index("FREEAIR")
    dcol = header.index("DATE") if header.count("DATE") == 1 else -1
    tcol = header.index("TIME") if header.count("TIME") == 1 else -1
    out = []
    stamps = []
    for line in lines[1:]:
        fields = line.split("\t")
        if len(fields) > len(header) or fields[0].upper() != sid.upper():
            return "parse", None
        s = fields[col].strip() if col < len(fields) else ""
        if not s:
            continue
        if not re.fullmatch(r"-?\d+(\.\d)?", s):
            return "off_lattice", None
        try:
            t = Decimal(s) * 10
        except InvalidOperation:
            return "off_lattice", None
        if t != t.to_integral_value():
            return "off_lattice", None
        t = int(t)
        if not -9999 < t < 9999:
            return "sentinel", None
        out.append(t)
        stamps.append(stamp(fields, dcol, tcol))
    return None, (out, stamps)


def stamp(fields, dcol, tcol):
    if dcol < 0 or tcol < 0 or max(dcol, tcol) >= len(fields):
        return None
    ds = fields[dcol].strip()
    ts = fields[tcol].strip()
    if len(ds) != 8 or not ds.isdigit() or not ts:
        return None
    try:
        tv = float(Decimal(ts))
    except (InvalidOperation, ValueError):
        return None
    return (ds, tv)


def classify(v, stamps):
    if len(v) < 1000:
        return "too_few"
    d = set(v)
    if len(d) < 50:
        return "low_distinct"
    if sum(x % 10 == 0 for x in d) / len(d) > 0.30:
        return "integer_mgal"
    for start in range(0, len(v), 200):
        blk = v[start:start + 200]
        if len(blk) >= 50 and sum(x % 10 == 0 for x in blk) / len(blk) > 0.50:
            return "integer_mgal_segment"
    # longest run of exact zeros
    longest, cur = 0, 0
    for x in v:
        cur = cur + 1 if x == 0 else 0
        if cur > longest:
            longest = cur
    if longest >= 10:
        return "placeholder_zero_run"
    steps = [b - a for a, b in zip(v, v[1:])]
    moving = [x for x in steps if x]
    if not moving or Counter(x % 5 for x in moving)[0] > 0.40 * len(moving):
        return "coarse_step"
    held = steps.count(0) > 0.50 * len(steps)
    if held and sum(1 for x in moving if -4 <= x <= 4) < 0.30 * len(moving):
        return "held_coarse"
    if abs(statistics.median(v)) > 5000:
        return "implausible_level"
    # stale fill: one value (frozen placeholder record) > 10% of the cruise
    if Counter(v).most_common(1)[0][1] > 0.10 * len(v):
        return "stale_fill"
    # time order: > 1% backward steps; a missing/unparsable stamp is backward
    rev = 0
    for i in range(1, len(stamps)):
        p, q = stamps[i - 1], stamps[i]
        if p is None or q is None or (q[0], q[1]) < (p[0], p[1]):
            rev += 1
    if rev * 100 > len(stamps) - 1:
        return "time_order"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID, "m77t")

    with open(a.sources) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in f if l.strip()]
    if len(sources) != 208:
        err(f"sources.tsv rows {len(sources)} != 208")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    by_sid = {}
    for r in index:
        for k in REQ_FIELDS:
            if k not in r:
                err(f"index row missing {k}: {r.get('sample_path')}")
        by_sid[r["survey_id"]] = r

    expect = {}
    seen = {}
    reasons = Counter()
    for s in sources:
        sid = s["survey_id"]
        reason, dec = decode(os.path.join(dl, s["file"]), sid)
        vals = None
        if reason is None:
            vals, stamps = dec
            reason = classify(vals, stamps)
        if reason is None:
            b = struct.pack(f"<{len(vals)}h", *vals)
            h = hashlib.sha256(b).hexdigest()
            if h in seen:
                reason = "duplicate"
            else:
                seen[h] = sid
                expect[sid] = (vals, b)
        reasons[reason or "kept"] += 1
    print("reasons", dict(sorted(reasons.items())))

    if set(expect) != set(by_sid):
        err(f"kept set mismatch: only_verify={sorted(set(expect) - set(by_sid))[:10]} "
            f"only_index={sorted(set(by_sid) - set(expect))[:10]}")

    tot_b = tot_v = 0
    global_vals = Counter()
    for sid, (vals, b) in expect.items():
        r = by_sid.get(sid)
        if r is None:
            continue
        p = os.path.join(root, r["sample_path"])
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{sid}.bin":
            err(f"{sid}: unexpected sample_path {r['sample_path']}")
        if not os.path.isfile(p):
            err(f"{sid}: missing sample file")
            continue
        got = open(p, "rb").read()
        if got != b:
            err(f"{sid}: sample bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(b), "value_count": len(vals),
            "min": min(vals), "max": max(vals), "distinct": len(set(vals)),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                err(f"{sid}: index {k}={r.get(k)!r} expected {v!r}")
        if os.path.getsize(p) != len(b):
            err(f"{sid}: file size mismatch")
        if min(vals) == max(vals):
            err(f"{sid}: constant sample")
        top = Counter(vals).most_common(1)[0][1] / len(vals)
        if top > 0.10:
            err(f"{sid}: one value fills {top:.2%} of the sample")
        tot_b += len(b)
        tot_v += len(vals)
        global_vals.update(vals)

    n = len(expect)
    vc = sorted(len(v) for v, _ in expect.values())
    med = statistics.median(vc) if n else 0
    print(f"samples={n} values={tot_v} bytes={tot_b} median_values={med} global_distinct={len(global_vals)}")
    if n < 20:
        err(f"only {n} samples")
    if med < 1000:
        err(f"median sample {med} < 1000 values")
    if len(global_vals) < 1000:
        err(f"global distinct values {len(global_vals)} < 1000")

    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        err("manifest must declare exactly one primary series " + SERIES_ID)
    else:
        if prim[0]["sample_count"] != n:
            err(f"manifest sample_count {prim[0]['sample_count']} != {n}")
        if prim[0]["total_size_bytes"] != tot_b:
            err(f"manifest total_size_bytes {prim[0]['total_size_bytes']} != {tot_b}")
    if len(index) != n:
        err(f"index rows {len(index)} != kept {n}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    extra = set(os.listdir(sdir)) - {f"{sid}.bin" for sid in expect}
    if extra:
        err(f"stray files in sample dir: {sorted(extra)[:5]}")

    if errors:
        sys.exit(f"verify FAILED with {len(errors)} errors")
    print("verify OK")


if __name__ == "__main__":
    main()
