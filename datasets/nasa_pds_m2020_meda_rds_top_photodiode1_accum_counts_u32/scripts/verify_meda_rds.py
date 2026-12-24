#!/usr/bin/env python3
"""Independent verification of the MEDA RDS TOP_SE_1_ACCUM uint32 samples.

Re-parses every pinned CSV with the csv module (text mode, newline=''),
looks up columns by header name, re-applies the same row and sol policy as
the builder (drop empty RDS_TOP_SE_1_ACCUM; drop filled rows whose
RDS_CUMULATE_NUMBER is empty; skip a sol with any filled row whose cumulate
number is not 32, with < 1,000 kept values, or with one value >= 80% of
values), rebuilds each sample with array('I') (not struct.pack) and
byte-compares it, then checks index fields, min/max/distinct from the stored
uint32, ingest stats and the manifest totals.  Rejects constant or
degenerate samples.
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

DATASET_ID = "nasa_pds_m2020_meda_rds_top_photodiode1_accum_counts_u32"
SERIES_ID = "meda_rds_top_se1_accum_counts_u32"
EXPECTED_FIRST = ["SCLK", "LMST", "LTST", "RDS_CUMULATE_NUMBER", "RDS_LAT_SE_1_PSTD", "RDS_LAT_SE_1_ACCUM"]
EXPECTED_LAST = ["RDS_INT_TMP_PE_PSTD", "RDS_INT_TMP_PE_ACCUM"]


def fail(msg):
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def load_inventory(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def derive(raw_bytes, expected_records):
    text = raw_bytes.decode("ascii")
    rd = csv.reader(io.StringIO(text, newline=""))
    header = next(rd)
    if (len(header) != 98 or header[:6] != EXPECTED_FIRST or header[-2:] != EXPECTED_LAST
            or len(set(header)) != 98):
        raise ValueError(f"unexpected header ({len(header)} fields)")
    ci = header.index("RDS_CUMULATE_NUMBER")
    ti = header.index("RDS_TOP_SE_1_ACCUM")
    hi = header.index("RDS_TOP_SE_1_HG_ACCUM")
    if header[ti - 1] != "RDS_TOP_SE_1_PSTD" or header[hi - 1] != "RDS_TOP_SE_1_HG_PSTD":
        raise ValueError("TOP_SE_1 column pairing differs")
    vals = array.array("I")
    n = empty = cum_missing = non32 = both = 0
    for rec in rd:
        n += 1
        if len(rec) != 98:
            raise ValueError(f"row {n} has {len(rec)} fields")
        c = rec[ci]
        if c != "" and not (c.isascii() and c.isdigit()):
            raise ValueError(f"row {n} cumulate {c!r}")
        s = rec[ti]
        if s == "":
            empty += 1
            continue
        if rec[hi] != "":
            both += 1
        if not (s.isascii() and s.isdigit()) or len(s) > 10:
            raise ValueError(f"row {n} TOP_SE_1_ACCUM {s!r}")
        v = int(s)
        if v > 0xFFFFFFFF:
            raise ValueError(f"row {n} TOP_SE_1_ACCUM {v} > uint32")
        if c == "":
            cum_missing += 1
            continue
        if c != "32":
            non32 += 1
            continue
        vals.append(v)
    if n != expected_records:
        raise ValueError(f"records {n} != {expected_records}")
    if not text.endswith("\r\n") or text.count("\r\n") != n + 1 or text.count("\n") != n + 1:
        raise ValueError("record delimiter is not CRLF throughout")
    return vals, n, empty, cum_missing, non32, both


def reason_for(vals, non32):
    if non32:
        return "cumulate_not_32"
    if len(vals) < 1000:
        return "fewer_than_1000_values"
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
    if array.array("I").itemsize != 4:
        fail("array('I') is not 4 bytes on this platform")
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_file = {r["source_file"]: r for r in index}
    if len(by_file) != len(index):
        fail("duplicate source_file in index")
    with open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")) as fh:
        stats = {s["file"]: s for s in json.load(fh)["files"]}
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(sample_dir))
    expected_names = set()
    tot_values = tot_bytes = 0
    skipped = Counter()
    for row in inv:
        p = os.path.join(root, "downloads", DATASET_ID, "csv", row["file"])
        raw = open(p, "rb").read()
        if len(raw) != int(row["size_bytes"]):
            fail(f"size {row['file']}")
        if hashlib.md5(raw).hexdigest() != row["md5"]:
            fail(f"md5 {row['file']}")
        try:
            vals, n, empty, cum_missing, non32, both = derive(raw, int(row["records"]))
        except (ValueError, OverflowError) as e:
            fail(f"parse {row['file']}: {e}")
        reason = reason_for(vals, non32)
        st = stats.get(row["file"])
        mine = (reason, empty, cum_missing, non32, both)
        theirs = st and (st["skip_reason"], st["empty_top1_rows"], st["cum_missing_rows"],
                         st["non32_top1_rows"], st["top1_and_hg_rows"])
        if theirs != mine:
            fail(f"ingest stats disagree for {row['file']}: {theirs} vs {mine}")
        if reason:
            skipped[reason] += 1
            if row["file"] in by_file:
                fail(f"{row['file']} should have been skipped ({reason}) but is indexed")
            continue
        ix = by_file.get(row["file"])
        if ix is None:
            fail(f"{row['file']} missing from index")
        name = f"sol_{int(row['sol']):04d}_{row['file'][-7:-4]}.u32"
        expected_names.add(name)
        if sys.byteorder != "little":
            vals.byteswap()
        exp = vals.tobytes()
        if ix["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            fail(f"sample_path {ix['sample_path']}")
        got = open(os.path.join(root, ix["sample_path"]), "rb").read()
        if got != exp:
            fail(f"sample bytes differ for {name}")
        stored = array.array("I", got)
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
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(got),
            "value_count": len(stored), "source_md5": row["md5"], "sol": int(row["sol"]),
            "source_records": n, "empty_top1_rows": empty, "cum_missing_rows": cum_missing,
            "min": lo, "max": hi, "distinct_values": distinct, "sha256": hashlib.sha256(got).hexdigest(),
        }
        for k, v in checks.items():
            if ix.get(k) != v:
                fail(f"index {name} field {k}: {ix.get(k)!r} != {v!r}")
        tot_values += len(stored)
        tot_bytes += len(got)
    if on_disk != expected_names:
        fail(f"sample dir mismatch: extra={sorted(on_disk - expected_names)[:5]} "
             f"missing={sorted(expected_names - on_disk)[:5]}")
    if len(index) != len(expected_names):
        fail("index row count != expected samples")
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != tot_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{tot_bytes}")
    vc = sorted(r["value_count"] for r in index)
    print(f"verify ok: samples={len(index)} values={tot_values} bytes={tot_bytes} "
          f"median_values={vc[len(vc)//2]} skipped={dict(skipped)}")


if __name__ == "__main__":
    main()
