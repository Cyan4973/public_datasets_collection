#!/usr/bin/env python3
"""Independent verification of the MEDA ATS1 uint16 samples.

Re-parses every pinned CSV with the csv module (text mode, newline=''), looks
up columns by header name, re-applies the same row and sol policy as the
builder (drop empty or non-integer ATS_ATS1 fields; skip a sol with any
integer outside 0..65535, with < 1,000 kept values, whose intra-session SCLK
steps are not 1 Hz (> 1% of steps <= 10 s deviate from 1.0 s by > 0.1 s), or
with one value >= 80% of values), rebuilds each sample with array('H') (not
struct.pack) and byte-compares it, then checks index fields, min/max/distinct
from the stored uint16, ingest stats and the manifest totals.  Rejects
constant or degenerate samples.
"""
import argparse
import array
import csv
import hashlib
import io
import json
import os
import sys
import tomllib
from collections import Counter
from decimal import Decimal

DATASET_ID = "nasa_pds_m2020_meda_ats_thermocouple_raw_counts_u16"
SERIES_ID = "meda_ats1_rsm50_thermocouple_counts_u16"
EXPECTED_HEADER = [
    "SCLK", "LMST", "LTST",
    "ATS_ATS1", "ATS_ATS2", "ATS_ATS3", "ATS_ATS4", "ATS_ATS5",
    "ATS_ATS1_PRT", "ATS_ATS2_PRT", "ATS_ATS3_PRT", "ATS_ATS4_PRT", "ATS_ATS5_PRT",
]
GAP = Decimal("10")
TOL = Decimal("0.1")
ONE = Decimal("1")


def fail(msg):
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def load_inventory(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def is_int(s):
    body = s[1:] if s.startswith("-") else s
    return body != "" and body.isascii() and body.isdigit()


def derive(raw_bytes, expected_records):
    text = raw_bytes.decode("ascii")
    rd = csv.reader(io.StringIO(text, newline=""))
    header = next(rd)
    if header != EXPECTED_HEADER:
        raise ValueError(f"header {header}")
    c1 = header.index("ATS_ATS1")
    ct = header.index("SCLK")
    vals = array.array("H")
    n = empty = nonint = oor = intra = off = 0
    prev = None
    for rec in rd:
        n += 1
        if len(rec) != 13:
            raise ValueError(f"row {n} has {len(rec)} fields")
        t = Decimal(rec[ct])  # raises on a malformed SCLK
        if prev is not None and t > prev and t - prev <= GAP:
            intra += 1
            if abs(t - prev - ONE) > TOL:
                off += 1
        prev = t
        s = rec[c1]
        if s == "":
            empty += 1
            continue
        if not is_int(s):
            nonint += 1
            continue
        x = int(s)
        if not 0 <= x <= 65535:
            oor += 1
            continue
        vals.append(x)
    if n != expected_records:
        raise ValueError(f"records {n} != {expected_records}")
    if not text.endswith("\r\n") or text.count("\r\n") != n + 1:
        raise ValueError("record delimiter is not CRLF throughout")
    return vals, {"records": n, "empty": empty, "nonint": nonint, "oor": oor, "intra": intra, "off": off}


def reason_for(vals, c):
    if c["oor"]:
        return "value_outside_u16"
    if len(vals) < 1000:
        return "fewer_than_1000_values"
    if c["intra"] == 0 or c["off"] > 0.01 * c["intra"]:
        return "cadence_not_1hz"
    if Counter(vals).most_common(1)[0][1] >= 0.8 * len(vals):
        return "one_value_ge_80pct"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    inv = load_inventory(a.inventory)
    if array.array("H").itemsize != 2:
        fail("array('H') is not 2 bytes on this platform")
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(index_path) as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_file = {r["source_file"]: r for r in index}
    if len(by_file) != len(index):
        fail("duplicate source_file in index")
    with open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")) as fh:
        stats = {s["file"]: s for s in json.load(fh)["files"]}
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(sample_dir))
    expected_names = set()
    tot_values = tot_bytes = empty_total = nonint_total = 0
    skipped = Counter()
    for row in inv:
        p = os.path.join(root, "downloads", DATASET_ID, "csv", row["file"])
        raw = open(p, "rb").read()
        if len(raw) != int(row["size_bytes"]):
            fail(f"size {row['file']}")
        if hashlib.md5(raw).hexdigest() != row["md5"]:
            fail(f"md5 {row['file']}")
        try:
            vals, c = derive(raw, int(row["records"]))
        except (ValueError, ArithmeticError) as e:
            fail(f"parse {row['file']}: {e}")
        reason = reason_for(vals, c)
        st = stats.get(row["file"])
        mine = (reason, c["empty"], c["nonint"], c["oor"], c["intra"], c["off"])
        theirs = st and (st["skip_reason"], st["empty_ats1_rows"], st["nonint_ats1_rows"],
                         st["out_of_range_ats1_rows"], st["intra_session_steps"], st["off_cadence_steps"])
        if theirs != mine:
            fail(f"ingest stats disagree for {row['file']}: {theirs} vs {mine}")
        if reason:
            skipped[reason] += 1
            if row["file"] in by_file:
                fail(f"{row['file']} should have been skipped ({reason}) but is indexed")
            continue
        empty_total += c["empty"]
        nonint_total += c["nonint"]
        ix = by_file.get(row["file"])
        if ix is None:
            fail(f"{row['file']} missing from index")
        name = f"sol_{int(row['sol']):04d}_{row['file'][-7:-4]}.u16"
        expected_names.add(name)
        if sys.byteorder != "little":
            vals.byteswap()
        exp = vals.tobytes()
        if ix["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            fail(f"sample_path {ix['sample_path']}")
        got = open(os.path.join(root, ix["sample_path"]), "rb").read()
        if got != exp:
            fail(f"sample bytes differ for {name}")
        stored = array.array("H", got)
        if sys.byteorder != "little":
            stored.byteswap()
        lo, hi = min(stored), max(stored)
        distinct = len(set(stored))
        if lo == hi or distinct < 2:
            fail(f"constant sample {name}")
        if len(stored) < 1000:
            fail(f"{name} has {len(stored)} values (< 1000)")
        top = Counter(stored).most_common(1)[0][1]
        if top >= 0.8 * len(stored):
            fail(f"{name}: one value fills {top}/{len(stored)}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(got),
            "value_count": len(stored), "source_md5": row["md5"], "sol": int(row["sol"]),
            "source_records": c["records"], "empty_ats1_rows": c["empty"], "nonint_ats1_rows": c["nonint"],
            "intra_session_steps": c["intra"], "off_cadence_steps": c["off"],
            "min": lo, "max": hi, "distinct_values": distinct, "sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, v in checks.items():
            if ix.get(k) != v:
                fail(f"index {name} field {k}: {ix.get(k)!r} != {v!r}")
        tot_values += len(stored)
        tot_bytes += len(got)
    if on_disk != expected_names:
        fail(f"sample dir has unexpected/missing files: extra={sorted(on_disk - expected_names)[:5]} missing={sorted(expected_names - on_disk)[:5]}")
    if len(index) != len(expected_names):
        fail("index row count != expected samples")
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != tot_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(index)}/{tot_bytes}")
    vc = sorted(r["value_count"] for r in index)
    print(f"verify ok: samples={len(index)} values={tot_values} bytes={tot_bytes} "
          f"median_values={vc[len(vc)//2]} empty_ats1_rows={empty_total} nonint_ats1_rows={nonint_total} skipped={dict(skipped)}")


if __name__ == "__main__":
    main()
