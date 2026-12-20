#!/usr/bin/env python3
"""Build snd_scania_componentx_hist397_counts_u32 from the local CSVs.

One uint32 little-endian sample per (split, vehicle): the vehicle's readouts in
increasing time_step order, each readout contributing the 36 histogram bins
397_0..397_35 in bin order (row-major readout x bin). Rows with any empty 397
cell are dropped whole (counted); any other non-integer / out-of-range value is
fatal. Values are written raw (lifetime-cumulative counters as published)."""
import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import statistics
import sys
from array import array

DATASET_ID = "snd_scania_componentx_hist397_counts_u32"
SERIES_ID = "scania_hist397_counts_u32"
NBINS = 36
MEDIAN_FLOOR = 1000


def fatal(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_sources(path):
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def parse_split(path):
    csv.field_size_limit(1 << 20)
    vehicles = {}          # vid -> [array('d') ts, array('I') vals]
    noncontig = set()
    oor = {}               # vid -> number of rows with an integer value >= 2^32
    oor_max = 0
    st = {"rows": 0, "dropped_rows_empty_397": 0, "partially_empty_dropped_rows": 0}
    with open(path, newline="", encoding="ascii") as fh:
        reader = csv.reader(fh)
        hdr = next(reader)
        ncol = len(hdr)
        if hdr[:2] != ["vehicle_id", "time_step"]:
            fatal(f"{path}: header starts {hdr[:2]}")
        names = [f"397_{k}" for k in range(NBINS)]
        if [c for c in hdr if c.startswith("397_")] != names:
            fatal(f"{path}: 397 columns are not exactly 397_0..397_35")
        idx = [hdr.index(n) for n in names]
        last_vid = None
        two32 = float(1 << 32)
        for row in reader:
            if len(row) != ncol:
                fatal(f"{path}: row {st['rows'] + 2} has {len(row)} fields, want {ncol}")
            st["rows"] += 1
            if not row[0].isdigit():
                fatal(f"{path}: bad vehicle_id {row[0]!r}")
            vid = int(row[0])
            ts = float(row[1])
            if not math.isfinite(ts):
                fatal(f"{path}: non-finite time_step {row[1]!r}")
            ent = vehicles.get(vid)
            if ent is not None and vid != last_vid:
                noncontig.add(vid)
            last_vid = vid
            cells = [row[i] for i in idx]
            nempty = sum(1 for c in cells if c == "")
            if nempty:
                st["dropped_rows_empty_397"] += 1
                if nempty < NBINS:
                    st["partially_empty_dropped_rows"] += 1
                if ent is None:
                    vehicles[vid] = [array("d"), array("I")]
                continue
            vals = []
            row_oor = False
            for c in cells:
                x = float(c)
                if not (math.isfinite(x) and x == int(x) and x >= 0.0):
                    fatal(f"{path}: vehicle {vid} time_step {row[1]}: invalid 397 value {c!r}")
                if x >= two32:
                    row_oor = True
                    oor_max = max(oor_max, int(x))
                vals.append(int(x))
            if ent is None:
                ent = vehicles[vid] = [array("d"), array("I")]
            if row_oor:
                # Integer count beyond uint32: the whole vehicle is excluded later (no clamp/drop-row).
                oor[vid] = oor.get(vid, 0) + 1
                continue
            ent[0].append(ts)
            ent[1].extend(vals)
    st["vehicles_in_file"] = len(vehicles)
    st["vehicles_excluded_value_ge_2p32"] = sorted(oor)
    st["rows_with_value_ge_2p32"] = sum(oor.values())
    st["max_value_ge_2p32"] = oor_max
    for vid in oor:
        del vehicles[vid]
    st["noncontiguous_vehicles"] = len(noncontig)
    # Order check: strictly increasing time_step per vehicle; otherwise stable sort.
    sorted_v = 0
    dup_ts = 0
    for vid, (ts, vals) in vehicles.items():
        inc = all(ts[i] < ts[i + 1] for i in range(len(ts) - 1))
        if inc and vid not in noncontig:
            continue
        if not inc:
            order = sorted(range(len(ts)), key=lambda i: ts[i])  # stable
            nts = array("d", (ts[i] for i in order))
            nv = array("I")
            for i in order:
                nv.extend(vals[i * NBINS:(i + 1) * NBINS])
            vehicles[vid] = [nts, nv]
            ts = nts
            sorted_v += 1
        dup_ts += sum(1 for i in range(len(ts) - 1) if ts[i] == ts[i + 1])
    st["vehicles_resorted_by_time_step"] = sorted_v
    st["duplicate_time_step_pairs"] = dup_ts
    return vehicles, st


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little" or array("I").itemsize != 4:
        fatal("needs a little-endian host with 4-byte array('I')")
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sources = load_sources(a.sources)

    per_split = {}
    split_stats = {}
    for s in sources:
        path = os.path.join(dl, s["file"])
        if not os.path.isfile(path) or os.path.getsize(path) != int(s["size_bytes"]):
            fatal(f"missing or wrong-size source {path}; run download.sh")
        print(f"parsing {s['split']} {path}", flush=True)
        veh, st = parse_split(path)
        per_split[s["split"]] = veh
        split_stats[s["split"]] = st
        print(f"  {s['split']}: {json.dumps(st)}", flush=True)

    # Candidate samples (non-empty, non-constant).
    cands = []
    for split in [s["split"] for s in sources]:
        st = split_stats[split]
        st["vehicles_without_kept_rows"] = 0
        st["constant_samples_excluded"] = 0
        for vid in sorted(per_split[split]):
            ts, vals = per_split[split][vid]
            if len(vals) == 0:
                st["vehicles_without_kept_rows"] += 1
                continue
            if min(vals) == max(vals):
                st["constant_samples_excluded"] += 1
                continue
            cands.append((split, vid))
    pooled_median = statistics.median(len(per_split[sp][v][1]) for sp, v in cands)
    train_median = statistics.median(len(per_split[sp][v][1]) for sp, v in cands if sp == "train")
    if pooled_median >= MEDIAN_FLOOR:
        decision = "all_splits"
        chosen = cands
    else:
        decision = "train_only"
        chosen = [c for c in cands if c[0] == "train"]
        if train_median < MEDIAN_FLOOR:
            fatal(f"train median {train_median} values below floor {MEDIAN_FLOOR}")
    print(f"pooled_median_values={pooled_median} train_median_values={train_median} decision={decision}")

    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    if os.path.isdir(os.path.join(root, "samples", DATASET_ID)):
        shutil.rmtree(os.path.join(root, "samples", DATASET_ID))
    os.makedirs(sdir)
    os.makedirs(idir, exist_ok=True)
    os.makedirs(fdir, exist_ok=True)

    n_vals = 0
    n_bytes = 0
    ge16 = ge24 = zeros = 0
    gmax = 0
    dec = inc_tr = 0
    sizes = []
    hashes = set()
    rows_out = []
    for split, vid in chosen:
        ts, vals = per_split[split][vid]
        data = vals.tobytes()
        name = f"{split}_v{vid:06d}.bin"
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(data)
        h = hashlib.sha256(data).hexdigest()
        hashes.add(h)
        n = len(vals)
        mn, mx = min(vals), max(vals)
        gmax = max(gmax, mx)
        n_vals += n
        n_bytes += len(data)
        sizes.append(n)
        ge16 += sum(1 for x in vals if x >= 65536)
        ge24 += sum(1 for x in vals if x >= 1 << 24)
        zeros += vals.count(0)
        for i in range(NBINS, n):
            if vals[i] < vals[i - NBINS]:
                dec += 1
            else:
                inc_tr += 1
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
            "split": split, "vehicle_id": vid, "readout_count": n // NBINS,
            "bins_per_readout": NBINS, "time_step_first": ts[0], "time_step_last": ts[-1],
            "min_value": mn, "max_value": mx, "sha256": h,
        })
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    ids = {sp: set(per_split[sp]) for sp in per_split}
    sp_names = list(ids)
    overlap = {f"{x}&{y}": len(ids[x] & ids[y]) for i, x in enumerate(sp_names) for y in sp_names[i + 1:]}
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "decision": decision,
        "pooled_median_values": pooled_median, "train_median_values": train_median,
        "sample_count": len(rows_out), "total_values": n_vals, "total_size_bytes": n_bytes,
        "median_sample_values": statistics.median(sizes), "min_sample_values": min(sizes),
        "max_sample_values": max(sizes), "max_value": gmax,
        "fraction_ge_2p16": ge16 / n_vals, "fraction_ge_2p24": ge24 / n_vals,
        "fraction_zero": zeros / n_vals, "distinct_sample_hashes": len(hashes),
        "bin_transitions_nondecreasing": inc_tr, "bin_transitions_decreasing": dec,
        "vehicle_id_overlap_between_splits": overlap, "splits": split_stats,
    }
    with open(os.path.join(fdir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
    print(json.dumps(summary, indent=2, sort_keys=True))
    if len(hashes) != len(rows_out):
        fatal("duplicate sample payloads")


if __name__ == "__main__":
    main()
