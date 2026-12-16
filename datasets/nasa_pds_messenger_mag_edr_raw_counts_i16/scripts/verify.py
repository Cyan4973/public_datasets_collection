#!/usr/bin/env python3
"""Verify: independent re-decode of every local MAG EDR table and byte-exact
comparison with the emitted samples, plus index, manifest and degeneracy checks.

The decode here does not use scripts/mag_tab.py: it reads the FIXED_LENGTH
records with the label's START_BYTE/BYTES column offsets (TIME_TAG 1..14,
ACTUAL_RANGE 17, SAMPLE_X 20..25, SAMPLE_Y 28..33, SAMPLE_Z 36..41, CR LF at
42..43) and re-derives the 20 sps cadence from TIME_TAG.
Missing-value policy (same as build): no row may be dropped; any row with
ACTUAL_RANGE != 0 or a sample outside int16 is fatal.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_messenger_mag_edr_raw_counts_i16"
FIELDS = {"sample_z_i16": (35, 41, "SAMPLE_Z"), "sample_x_i16": (19, 25, "SAMPLE_X")}
REC = 43


def fail(msg):
    print("FAIL: " + msg)
    sys.exit(1)


def decode(path, rows):
    data = open(path, "rb").read()
    if len(data) != rows * REC:
        fail(f"{path}: size {len(data)} != {rows}*{REC}")
    cols = {sid: [] for sid in FIELDS}
    n05 = 0
    prev = None
    for i in range(rows):
        r = data[i * REC:(i + 1) * REC]
        if r[41:43] != b"\r\n" or r[14:16] != b", " or r[17:19] != b", " \
                or r[25:27] != b", " or r[33:35] != b", ":
            fail(f"{path}: row {i} separators")
        if r[16:17] != b"0":
            fail(f"{path}: row {i} ACTUAL_RANGE {r[16:17]!r} (no row may be dropped)")
        t = round(float(r[0:14]) * 100)
        if prev is not None:
            if t <= prev:
                fail(f"{path}: row {i} TIME_TAG not increasing")
            if t - prev == 5:
                n05 += 1
        prev = t
        for sid, (a, b, _) in FIELDS.items():
            v = int(r[a:b])
            if not -32768 <= v <= 32767:
                fail(f"{path}: row {i} {sid} {v} outside int16")
            cols[sid].append(v)
    frac = n05 / (rows - 1)
    if frac < 0.995:
        fail(f"{path}: only {frac:.5f} of TIME_TAG steps are 0.05 s")
    return cols, frac


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, rdir = a.data_root, a.recipe_dir
    with open(os.path.join(rdir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    def read_tsv(path):
        out = []
        with open(path) as f:
            hdr = f.readline().rstrip("\n").split("\t")
            for line in f:
                if line.strip():
                    out.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
        return out

    dl_dir = os.path.join(root, "downloads", DATASET_ID)
    cands = read_tsv(os.path.join(rdir, "candidates.tsv"))
    days = read_tsv(os.path.join(dl_dir, "selected.tsv"))
    rejected = {}
    with open(os.path.join(dl_dir, "rejected.tsv")) as f:
        for line in f:
            if line.strip():
                pid, md5, why = line.rstrip("\n").split("\t", 2)
                rejected[(pid, md5)] = why
    by_slot = {}
    for c in cands:
        by_slot.setdefault(c["slot"], []).append(c)
    if len(by_slot) != 24:
        fail(f"candidates.tsv has {len(by_slot)} slots, expected 24")
    if len(days) < 20 or len({d["slot"] for d in days}) != len(days) \
            or len({d["product_id"] for d in days}) != len(days):
        fail(f"selected.tsv must list >= 20 distinct slots/products, got {len(days)}")
    # each kept day must be a pinned candidate of its slot, and every
    # lower-ranked candidate of that slot must have been rejected by validation
    for d in days:
        pins = [c for c in by_slot.get(d["slot"], []) if c["product_id"] == d["product_id"]]
        if len(pins) != 1 or pins[0] != d:
            fail(f"selected {d['product_id']} (slot {d['slot']}) does not match candidates.tsv pins")
        for c in by_slot[d["slot"]]:
            if int(c["rank"]) < int(d["rank"]) and (c["product_id"], c["md5"]) not in rejected:
                fail(f"slot {d['slot']}: {c['product_id']} (rank {c['rank']}) skipped but not in rejected.tsv")
    for d in days:
        print(f"selected slot={d['slot']} rank={d['rank']} {d['product_id']} {d['date']}")
    for (pid, _), why in sorted(rejected.items()):
        print(f"rejected {pid}: {why}")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_key = {(r["series_id"], r["source_product_id"]): r for r in index}
    if len(by_key) != len(index) or len(index) != 2 * len(days):
        fail(f"index has {len(index)} rows, expected {2 * len(days)} unique")

    totals = {sid: [0, 0] for sid in FIELDS}
    seen_hashes = set()
    for d in days:
        pid, rows = d["product_id"], int(d["rows"])
        cols, frac = decode(os.path.join(root, "downloads", DATASET_ID, "tab", pid + ".TAB"), rows)
        for sid, vals in cols.items():
            r = by_key.get((sid, pid))
            if r is None:
                fail(f"index lacks {sid}/{pid}")
            expect = struct.pack(f"<{len(vals)}h", *vals)
            p = os.path.join(root, r["sample_path"])
            got = open(p, "rb").read()
            if got != expect:
                fail(f"{p}: bytes differ from independent decode")
            checks = {
                "dataset_id": DATASET_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(expect), "value_count": rows,
                "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(expect).hexdigest(), "source_field": FIELDS[sid][2],
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    fail(f"{sid}/{pid}: index {k}={r.get(k)!r} expected {v!r}")
            if r["sample_path"] != f"samples/{DATASET_ID}/{sid}/{pid}.bin":
                fail(f"{sid}/{pid}: unexpected sample_path {r['sample_path']}")
            # degeneracy: non-constant, many distinct values, not a step function
            distinct = len(set(vals))
            changes = sum(1 for i in range(1, len(vals)) if vals[i] != vals[i - 1])
            if distinct < 200 or changes < 0.5 * len(vals):
                fail(f"{sid}/{pid}: degenerate (distinct={distinct}, changes={changes})")
            if r["sha256"] in seen_hashes:
                fail(f"{sid}/{pid}: duplicate sample content")
            seen_hashes.add(r["sha256"])
            totals[sid][0] += 1
            totals[sid][1] += len(expect)
        print(f"ok {pid} rows={rows} full_rate_fraction={frac:.6f} "
              f"z=[{min(cols['sample_z_i16'])},{max(cols['sample_z_i16'])}] "
              f"x=[{min(cols['sample_x_i16'])},{max(cols['sample_x_i16'])}]", flush=True)

    mser = {s["id"]: s for s in man["series"]}
    if set(mser) != set(FIELDS):
        fail(f"manifest series {sorted(mser)} != {sorted(FIELDS)}")
    for sid, (n, b) in totals.items():
        s = mser[sid]
        if s["sample_count"] != n or s["total_size_bytes"] != b:
            fail(f"manifest {sid}: sample_count/total_size {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {n}/{b}")
        if s["role"] != "primary" or s["numeric_kind"] != "int" or s["bit_width"] != 16:
            fail(f"manifest {sid}: role/kind/width")
        sdir = os.path.join(root, "samples", DATASET_ID, sid)
        files = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
        if len(files) != n:
            fail(f"{sdir}: {len(files)} .bin files, expected {n}")
        print(f"series {sid}: samples={n} bytes={b}")
    print("verify OK")


if __name__ == "__main__":
    main()
