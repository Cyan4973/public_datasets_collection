#!/usr/bin/env python3
"""Independent verifier for snd_scania_componentx_hist397_counts_u32.

Re-derives every sample from the source CSVs with a separate parser (plain
line splitting + decimal.Decimal instead of csv + float), applies the same
policy (drop rows with any empty 397 cell, fatal on any other invalid value,
order readouts by time_step, exclude constant samples, pooled-median split
decision), and byte-compares against the written samples. Also checks source
sha256 pins, index fields, manifest totals, no stray files, and degeneracy."""
import argparse
import csv
import hashlib
import json
import os
import statistics
import struct
import sys
import tomllib
from decimal import Decimal, InvalidOperation

DATASET_ID = "snd_scania_componentx_hist397_counts_u32"
SERIES_ID = "scania_hist397_counts_u32"
NBINS = 36
REQUIRED = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4}


def fail(msg):
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 24)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def derive(path):
    """Return {vid: (ts_list, bytes)} and dropped-row count."""
    per = {}
    dropped = 0
    oor = set()
    with open(path, "rb") as fh:
        hdr = fh.readline().decode("ascii").rstrip("\r\n").split(",")
        ncol = len(hdr)
        cols = [i for i, c in enumerate(hdr) if c.startswith("397_")]
        if [hdr[i] for i in cols] != [f"397_{k}" for k in range(NBINS)]:
            fail(f"{path}: 397 columns")
        if hdr[0] != "vehicle_id" or hdr[1] != "time_step":
            fail(f"{path}: id columns")
        lo, hi = cols[0], cols[-1] + 1
        if cols != list(range(lo, hi)):
            fail(f"{path}: 397 columns not contiguous")
        two32 = 1 << 32
        for line in fh:
            parts = line.decode("ascii").rstrip("\r\n").split(",")
            if len(parts) != ncol:
                fail(f"{path}: row with {len(parts)} fields")
            vid = int(parts[0])
            ts = Decimal(parts[1])
            cells = parts[lo:hi]
            ent = per.setdefault(vid, [[], []])
            if "" in cells:
                dropped += 1
                continue
            out = []
            big = False
            for c in cells:
                try:
                    d = Decimal(c)
                except InvalidOperation:
                    fail(f"{path}: unparseable value {c!r}")
                if not d.is_finite() or d != d.to_integral_value():
                    fail(f"{path}: non-integer value {c!r}")
                v = int(d)
                if v < 0:
                    fail(f"{path}: negative value {c!r}")
                if v >= two32:
                    big = True
                out.append(v)
            if big:
                oor.add(vid)
                continue
            ent[0].append(ts)
            ent[1].append(struct.pack("<36I", *out))
    res = {}
    for vid, (tss, rows) in per.items():
        if vid in oor:
            continue
        order = sorted(range(len(tss)), key=lambda i: tss[i])
        res[vid] = ([tss[i] for i in order], b"".join(rows[i] for i in order))
        per[vid] = None
    return res, dropped, sorted(oor)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    with open(a.sources, encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    dl = os.path.join(root, "downloads", DATASET_ID)

    with open(os.path.join(root, "filtered", DATASET_ID, "build_summary.json")) as fh:
        summary = json.load(fh)

    derived = {}
    for s in sources:
        path = os.path.join(dl, s["file"])
        if os.path.getsize(path) != int(s["size_bytes"]):
            fail(f"{path}: size")
        if os.environ.get("SKIP_SOURCE_SHA") != "1":
            if sha256_file(path) != s["sha256"]:
                fail(f"{path}: sha256 mismatch with pin")
        print(f"deriving {s['split']}", flush=True)
        res, dropped, oor = derive(path)
        if oor != summary["splits"][s["split"]]["vehicles_excluded_value_ge_2p32"]:
            fail(f"{s['split']}: out-of-uint32 vehicles {oor} != build summary")
        if dropped != summary["splits"][s["split"]]["dropped_rows_empty_397"]:
            fail(f"{s['split']}: dropped rows {dropped} != build summary")
        print(f"  {s['split']}: vehicles={len(res)} dropped_rows_empty_397={dropped} excluded_ge_2p32={oor}", flush=True)
        derived[s["split"]] = res

    cands = []
    for s in sources:
        for vid in sorted(derived[s["split"]]):
            vals = derived[s["split"]][vid][1]
            if vals and vals != vals[:4] * (len(vals) // 4):
                cands.append((s["split"], vid))
    pooled = statistics.median(len(derived[sp][v][1]) // 4 for sp, v in cands)
    chosen = cands if pooled >= 1000 else [c for c in cands if c[0] == "train"]
    decision = "all_splits" if pooled >= 1000 else "train_only"
    if decision != summary["decision"]:
        fail(f"decision {decision} != build {summary['decision']}")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    if len(index) != len(chosen):
        fail(f"index rows {len(index)} != expected samples {len(chosen)}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(sdir))
    if len(on_disk) != len(chosen) or set(os.listdir(os.path.join(root, "samples", DATASET_ID))) != {SERIES_ID}:
        fail("stray or missing files under samples dir")

    total_bytes = 0
    total_vals = 0
    sizes = []
    hashes = set()
    gmax = 0
    ge16 = 0
    for row, (split, vid) in zip(index, chosen):
        for k, v in REQUIRED.items():
            if row.get(k) != v:
                fail(f"index field {k}={row.get(k)!r}")
        tss, expect = derived[split][vid]
        vals = struct.unpack(f"<{len(expect) // 4}I", expect)
        name = f"{split}_v{vid:06d}.bin"
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        if row["sample_path"] != rel or row["split"] != split or row["vehicle_id"] != vid:
            fail(f"index order/path mismatch at {row['sample_path']}")
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != expect:
            fail(f"{rel}: bytes differ from independent derivation")
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(got):
            fail(f"{rel}: size fields")
        if row["readout_count"] * NBINS != len(vals) or len(vals) % NBINS:
            fail(f"{rel}: readout_count")
        if row["min_value"] != min(vals) or row["max_value"] != max(vals):
            fail(f"{rel}: min/max")
        if min(vals) == max(vals):
            fail(f"{rel}: constant sample")
        h = hashlib.sha256(got).hexdigest()
        if row["sha256"] != h:
            fail(f"{rel}: sha256 field")
        hashes.add(h)
        total_bytes += len(got)
        total_vals += len(vals)
        sizes.append(len(vals))
        gmax = max(gmax, max(vals))
        ge16 += sum(1 for x in vals if x >= 65536)

    if len(hashes) != len(index):
        fail("duplicate sample payloads")
    med = statistics.median(sizes)
    if med < 1000:
        fail(f"median sample values {med} < 1000")
    if total_vals < 10000:
        fail("below value floor")
    if gmax < (1 << 24):
        fail(f"max value {gmax} does not use the upper bytes of uint32")
    if ge16 / total_vals < 0.10:
        fail(f"only {ge16 / total_vals:.3f} of values >= 2^16 (hollow 32-bit)")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    ser = ser[0]
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    print(f"OK samples={len(index)} values={total_vals} bytes={total_bytes} median_values={med} "
          f"max={gmax} frac_ge_2p16={ge16 / total_vals:.4f} decision={decision}")


if __name__ == "__main__":
    main()
