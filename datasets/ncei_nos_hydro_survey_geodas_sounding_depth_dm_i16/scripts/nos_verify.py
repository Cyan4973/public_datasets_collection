#!/usr/bin/env python3
"""Independent verifier for the NOS GEODAS sounding-depth int16 recipe.

Re-decodes every downloaded survey with csv + decimal.Decimal (not the
builder's regex/integer path), re-applies the same screens with a
precomputed foot-lattice set, and checks: the kept survey set, byte
equality of every sample, index fields (incl. min/max/distinct/lattice),
non-degeneracy, floors, and the manifest's sample_count / total_size_bytes.
"""
import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

DATASET_ID = "ncei_nos_hydro_survey_geodas_sounding_depth_dm_i16"
SERIES_ID = "sounding_depth_dm_i16"
FIELDS = ["survey_id", "lat", "long", "depth", "quality_code", "active"]
TEN = Decimal(10)
LATTICE = {int((Decimal(k) * Decimal("3.048")).quantize(Decimal(1), rounding=ROUND_HALF_UP))
           for k in range(-10800, 10800)}


def fail(msg):
    sys.exit("VERIFY FAILED: " + msg)


def read_tsv(path):
    with open(path) as f:
        return list(csv.DictReader(f, delimiter="\t"))


def decode(path, sid):
    """Return (values, None) or (None, reason)."""
    try:
        text = gzip.open(path, "rb").read().decode("ascii")
    except Exception:
        return None, "malformed"
    rd = csv.reader(io.StringIO(text, newline=""))
    rows = list(rd)
    if not rows or rows[0] != FIELDS:
        return None, "malformed"
    vals = []
    for r in rows[1:]:
        if len(r) != 6 or r[0] != sid or r[5] not in ("0", "1") or not r[4].isdigit():
            return None, "malformed"
        try:
            Decimal(r[1]), Decimal(r[2])
            d = Decimal(r[3])
        except InvalidOperation:
            return None, "malformed"
        if not d.is_finite() or d.as_tuple().exponent != -1 or r[3].strip() != r[3] or r[3].startswith(("+", ".")) \
                or r[3].startswith("-."):
            return None, "not_one_decimal"
        if r[5] != "1":
            continue
        dm = d * TEN
        if dm != dm.to_integral_value():
            return None, "not_one_decimal"
        v = int(dm)
        if v < -32768 or v > 32767:
            return None, "int16_range"
        vals.append(v)
    return vals, None


def screen(vals):
    if len(vals) < 1000:
        return "too_few"
    n = len(vals)
    on = sum(1 for v in vals if v in LATTICE)
    if on / n < 0.75:
        return "off_lattice"
    counts = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    if len(counts) < 10:
        return "low_distinct"
    if max(counts.values()) / n > 0.50:
        return "stale_fill"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sources = read_tsv(a.sources)
    ledger = read_tsv(os.path.join(dl, "download_manifest.tsv"))
    if [r["survey_id"] for r in ledger] != [s["survey_id"] for s in sources]:
        fail("ledger/sources mismatch")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_id = {r["survey_id"]: r for r in index}
    if len(by_id) != len(index):
        fail("duplicate survey ids in index")

    expected, seen_hash, reasons = [], set(), {}
    for led in ledger:
        sid = led["survey_id"]
        if led["status"] != "ok":
            reasons["not_downloaded"] = reasons.get("not_downloaded", 0) + 1
            continue
        path = os.path.join(dl, "xyz", sid + ".xyz.gz")
        if hashlib.sha256(open(path, "rb").read()).hexdigest() != led["sha256"]:
            fail("sha256 mismatch for %s" % path)
        vals, reason = decode(path, sid)
        if reason is None:
            reason = screen(vals)
        if reason is None:
            b = struct.pack("<%dh" % len(vals), *vals)
            h = hashlib.sha256(b).hexdigest()
            if h in seen_hash:
                reason = "duplicate"
            else:
                seen_hash.add(h)
        reasons[reason or "kept"] = reasons.get(reason or "kept", 0) + 1
        if reason is not None:
            if sid in by_id:
                fail("%s is indexed but should be excluded (%s)" % (sid, reason))
            continue
        expected.append(sid)
        r = by_id.get(sid)
        if r is None:
            fail("%s should be kept but is not indexed" % sid)
        p = os.path.join(root, r["sample_path"])
        data = open(p, "rb").read()
        if data != b:
            fail("payload mismatch for %s" % sid)
        n = len(vals)
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
               "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * n,
               "value_count": n, "min": min(vals), "max": max(vals), "distinct": len(set(vals)),
               "sha256": h, "source_sha256": led["sha256"],
               "sample_path": "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, sid)}
        for k, v in exp.items():
            if r.get(k) != v:
                fail("%s index field %s=%r expected %r" % (sid, k, r.get(k), v))
        lf = sum(1 for v in vals if v in LATTICE) / n
        if abs(r["foot_lattice_frac"] - lf) > 1e-6:
            fail("%s foot_lattice_frac mismatch" % sid)
        if min(vals) == max(vals):
            fail("%s is constant" % sid)
    if [r["survey_id"] for r in index] != expected:
        fail("index order/set differs from re-derived kept set")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(out_dir) if f.endswith(".bin"))
    if on_disk != sorted(sid + ".bin" for sid in expected):
        fail("stray or missing .bin files in %s" % out_dir)

    n_s = len(index)
    tot_b = sum(r["sample_size_bytes"] for r in index)
    tot_v = sum(r["value_count"] for r in index)
    vc = sorted(r["value_count"] for r in index)
    med = (vc[(n_s - 1) // 2] + vc[n_s // 2]) / 2
    if n_s < 50:
        fail("only %d samples" % n_s)
    if med < 1000 or tot_v < 10000:
        fail("below floor: median %s total %d" % (med, tot_v))
    if tot_b > 1_000_000_000:
        fail("primary output above 1 GB")
    man = tomllib.load(open(a.manifest, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != n_s or ser["total_size_bytes"] != tot_b:
        fail("manifest totals %d/%d differ from realized %d/%d"
             % (ser["sample_count"], ser["total_size_bytes"], n_s, tot_b))
    print("reasons=%s" % json.dumps(reasons, sort_keys=True))
    print("verify ok: samples=%d values=%d bytes=%d median_values=%s" % (n_s, tot_v, tot_b, med))


if __name__ == "__main__":
    main()
