#!/usr/bin/env python3
"""Independent verifier for bro_gld_groundwater_level_logger_mm_i16.

Re-derives every dossier from the local seriesAsCsv files with a separate
implementation (line split instead of the csv module, decimal.Decimal
instead of string arithmetic, dict-based de-duplication) and checks:
  * the set of emitted dossiers equals the independently qualifying set;
  * every sample's bytes equal the re-derived int16 LE values;
  * the sample index rows (fields, sizes, min/max, sha256);
  * manifest sample_count / total_size_bytes;
  * non-degeneracy (>= 10 distinct values, top value < 80%) and floors;
  * no emitted sample contains an aligned 168-value week of only multiples
    of 10 mm (1 cm resolution segment -> dossier excluded).
"""
import argparse
import decimal
import hashlib
import json
import os
import statistics
import sys
import tomllib
from array import array

DATASET_ID = "bro_gld_groundwater_level_logger_mm_i16"
SERIES_ID = "gld_assessed_groundwater_head_hourly_mm_i16"
HEADER = ["Tijdstip", "Voorlopige Waarde [m]", "Voorlopige Opmerking", "Beoordeelde Waarde [m]",
          "Beoordeelde Opmerking", "Controle Waarde [m]", "Controle Opmerking",
          "Onbekend Waarde [m]", "Onbekend Opmerking"]
LO, HI = 2_700_000, 4_500_000  # 45 and 75 minutes in ms
INDEX_FIELDS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    sys.exit("VERIFY FAIL: " + msg)


def rederive(path):
    with open(path, "rb") as f:
        text = f.read().decode("utf-8")
    lines = text.splitlines()
    if lines[0].lstrip("\ufeff").split(",") != HEADER:
        fail("%s: unexpected header" % path)
    by_time = {}
    sub_mm = False
    for line in lines[1:]:
        if not line:
            continue
        if '"' in line:
            fail("%s: quoted field not expected in seriesAsCsv: %r" % (path, line[:80]))
        parts = line.split(",")
        if len(parts) != 9:
            fail("%s: %d fields in %r" % (path, len(parts), line[:80]))
        if parts[3] == "" or parts[4] == "afgekeurd":
            continue
        try:
            d = decimal.Decimal(parts[3]) * 1000
        except decimal.InvalidOperation:
            fail("%s: non-numeric assessed value %r" % (path, parts[3]))
        if not d.is_finite():
            fail("%s: non-finite value %r" % (path, parts[3]))
        if d != d.to_integral_value():
            sub_mm = True
            continue
        t = int(parts[0])
        if t not in by_time:
            by_time[t] = int(d)
    if sub_mm:
        return None, "sub_mm_precision"
    ts = sorted(by_time)
    n = len(ts)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    hourly_gap = [LO <= g <= HI for g in gaps]
    keep = [(i > 0 and hourly_gap[i - 1]) or (i < n - 1 and hourly_gap[i]) for i in range(n)]
    vals = [by_time[t] for t, k in zip(ts, keep) if k]
    if len(vals) < 8000:
        return None, "too_few_hourly_values"
    if 2 * len(vals) < n:
        return None, "hourly_not_dominant"
    if not all(-32768 <= v <= 32767 for v in vals):
        return None, "out_of_int16_range"
    nblocks = len(vals) // 168
    for k in range(nblocks):
        if max(abs(v) % 10 for v in vals[168 * k:168 * (k + 1)]) == 0:
            return None, "cm_lattice_segment"
    freq = {}
    for v in vals:
        freq[v] = freq.get(v, 0) + 1
    if max(freq.values()) * 5 >= 4 * len(vals):
        return None, "dominant_value"
    if len(freq) < 10:
        return None, "too_few_distinct"
    return vals, "kept"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    with open(a.sources) as f:
        f.readline()
        ids = sorted(line.split("\t")[0] for line in f if line.strip())
    unavailable = set()
    up = os.path.join(dl, "unavailable.tsv")
    if os.path.exists(up):
        unavailable = {l.split("\t")[0] for l in open(up) if l.strip()}
    if len(unavailable) > 16:
        fail("%d dossiers unavailable" % len(unavailable))

    expected = {}
    digests = set()
    reasons = {}
    for bro in ids:
        if bro in unavailable:
            reasons["unavailable_upstream"] = reasons.get("unavailable_upstream", 0) + 1
            continue
        p = os.path.join(dl, "series", bro + ".csv")
        if not os.path.exists(p):
            fail("missing download %s" % p)
        vals, why = rederive(p)
        if vals is None:
            reasons[why] = reasons.get(why, 0) + 1
            continue
        blob = array("h", vals)
        if sys.byteorder != "little":
            blob.byteswap()
        blob = blob.tobytes()
        h = hashlib.sha256(blob).hexdigest()
        if h in digests:
            reasons["duplicate_dossier"] = reasons.get("duplicate_dossier", 0) + 1
            continue
        digests.add(h)
        expected[bro] = (blob, vals, h)
        reasons["kept"] = reasons.get("kept", 0) + 1
    print("re-derived outcomes:", json.dumps(reasons, sort_keys=True))

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    got = {}
    for r in rows:
        for k in INDEX_FIELDS:
            if k not in r:
                fail("index row missing %s" % k)
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            fail("index row metadata mismatch: %r" % r)
        bro = r["bro_id"]
        if bro in got:
            fail("duplicate index row %s" % bro)
        if r["sample_path"] != "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, bro):
            fail("unexpected sample_path %s" % r["sample_path"])
        got[bro] = r
    if set(got) != set(expected):
        fail("emitted set differs: extra=%s missing=%s" % (sorted(set(got) - set(expected))[:10],
                                                          sorted(set(expected) - set(got))[:10]))
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {fn[:-4] for fn in os.listdir(sdir) if fn.endswith(".bin")}
    if on_disk != set(expected):
        fail("sample directory holds %d files, expected %d" % (len(on_disk), len(expected)))
    total_vals = total_bytes = 0
    counts = []
    for bro, (blob, vals, h) in sorted(expected.items()):
        r = got[bro]
        with open(os.path.join(root, r["sample_path"]), "rb") as f:
            data = f.read()
        if data != blob:
            fail("%s: sample bytes differ from re-derivation" % bro)
        if r["sample_size_bytes"] != len(blob) or r["value_count"] != len(vals) or r["sha256"] != h:
            fail("%s: index size/count/sha mismatch" % bro)
        if r["min_value"] != min(vals) or r["max_value"] != max(vals):
            fail("%s: index min/max mismatch" % bro)
        if len(set(vals)) < 10:
            fail("%s: degenerate sample" % bro)
        total_vals += len(vals)
        total_bytes += len(blob)
        counts.append(len(vals))

    man = tomllib.load(open(a.manifest, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest must declare series %s once" % SERIES_ID)
    s = ser[0]
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total_bytes:
        fail("manifest counts %d/%d != realized %d/%d" % (s["sample_count"], s["total_size_bytes"],
                                                          len(expected), total_bytes))
    med = statistics.median(counts)
    if total_vals < 10_000 or med < 1000:
        fail("below floor: values=%d median=%s" % (total_vals, med))
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print(json.dumps({"samples": len(expected), "values": total_vals, "bytes": total_bytes,
                      "median_values": med, "min_values": min(counts), "max_values": max(counts)}))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
