#!/usr/bin/env python3
"""Independent verification of the MEDA PS CH6 uint32 samples.

Re-parses every pinned CSV with the csv module (text mode, newline=''), looks
up columns by header name, re-applies the same row and sol policy as the
builder (drop empty CH6; drop rows whose PS_PCONF_1 and PS_PCONF_2 are both
empty; skip a sol with any row whose PCONF is set to anything but ff/a3, with
< 1,000 kept values, or with one value >= 80% of values), rebuilds each
sample with array('I') (not struct.pack) and byte-compares it, then checks
index fields, min/max/distinct from the stored uint32, ingest stats and the
manifest totals.  Rejects constant or degenerate samples.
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

DATASET_ID = "nasa_pds_m2020_meda_ps_rsp2m_barocap_raw_counts_u32"
SERIES_ID = "meda_ps_ch6_rsp2m_barocap_counts_u32"
EXPECTED_HEADER = [
    "SCLK", "LMST", "LTST",
    "PS_P_CHANNEL_CH1", "PS_P_CHANNEL_CH2", "PS_P_CHANNEL_CH3", "PS_P_CHANNEL_CH4",
    "PS_P_CHANNEL_CH5", "PS_P_CHANNEL_CH6", "PS_P_CHANNEL_CH7", "PS_P_CHANNEL_CH8",
    "PS_PCONF_1", "PS_PCONF_2",
]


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
    if header != EXPECTED_HEADER:
        raise ValueError(f"header {header}")
    c6 = header.index("PS_P_CHANNEL_CH6")
    p1 = header.index("PS_PCONF_1")
    p2 = header.index("PS_PCONF_2")
    vals = array.array("I")
    n = 0
    empty = 0
    odd = 0
    unflagged = 0
    for rec in rd:
        n += 1
        if len(rec) != 13:
            raise ValueError(f"row {n} has {len(rec)} fields")
        if rec[p1] == "" and rec[p2] == "":
            unflagged += 1
            continue
        if (rec[p1], rec[p2]) != ("ff", "a3"):
            odd += 1
        s = rec[c6]
        if s == "":
            empty += 1
            continue
        if not s.isdigit() or not s.isascii():
            raise ValueError(f"row {n} CH6 {s!r}")
        vals.append(int(s))  # array('I') raises OverflowError above 2**32-1
    if n != expected_records:
        raise ValueError(f"records {n} != {expected_records}")
    if not text.endswith("\r\n") or text.count("\r\n") != n + 1:
        raise ValueError("record delimiter is not CRLF throughout")
    return vals, n, empty, odd, unflagged


def reason_for(vals, odd):
    if odd:
        return "pconf_not_ff_a3"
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
    tot_values = 0
    tot_bytes = 0
    empty_total = 0
    unflagged_total = 0
    skipped = Counter()
    for row in inv:
        p = os.path.join(root, "downloads", DATASET_ID, "csv", row["file"])
        raw = open(p, "rb").read()
        if len(raw) != int(row["size_bytes"]):
            fail(f"size {row['file']}")
        if hashlib.md5(raw).hexdigest() != row["md5"]:
            fail(f"md5 {row['file']}")
        try:
            vals, n, empty, odd, unflagged = derive(raw, int(row["records"]))
        except (ValueError, OverflowError) as e:
            fail(f"parse {row['file']}: {e}")
        reason = reason_for(vals, odd)
        st = stats.get(row["file"])
        if (st is None or st["skip_reason"] != reason or st["empty_ch6_rows"] != empty
                or st["non_ff_a3_rows"] != odd or st["pconf_unflagged_rows"] != unflagged):
            fail(f"ingest stats disagree for {row['file']}: "
                 f"{st and (st['skip_reason'], st['empty_ch6_rows'], st['non_ff_a3_rows'], st['pconf_unflagged_rows'])} "
                 f"vs {(reason, empty, odd, unflagged)}")
        empty_total += empty
        unflagged_total += unflagged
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
        sp = os.path.join(root, ix["sample_path"])
        if ix["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            fail(f"sample_path {ix['sample_path']}")
        got = open(sp, "rb").read()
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
            "source_records": n, "empty_ch6_rows": empty, "pconf_unflagged_rows": unflagged, "min": lo, "max": hi,
            "distinct_values": distinct, "sha256": hashlib.sha256(got).hexdigest(),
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
          f"median_values={vc[len(vc)//2]} empty_ch6_rows={empty_total} pconf_unflagged_rows={unflagged_total} skipped={dict(skipped)}")


if __name__ == "__main__":
    main()
