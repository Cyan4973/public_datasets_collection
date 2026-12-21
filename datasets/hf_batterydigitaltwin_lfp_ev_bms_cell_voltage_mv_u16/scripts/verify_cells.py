#!/usr/bin/env python3
"""Independently re-derive every vehicle-day sample and check the build.

Separate decode path from build_cells.py: rows are cut with a byte-level
row-start scan, fields are split with a hand-written quote-aware splitter
(no csv module), and volts are converted with float() then rounded, with the
residual required to be < 1e-6 mV-units (exact 1 mV lattice). The same frame
and day policy is applied; the re-derived bytes must equal the sample files
and the index sha256, and index metadata, dropped-day list, manifest totals
and degeneracy rules are checked.
"""
import argparse
import collections
import hashlib
import json
import os
import re
import struct
import tomllib
import zlib

SERIES_ID = "cell_voltage_mv_u16"
ROW_START = re.compile(rb"\n\d+,\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,")


def split_fields(line):
    parts = line.split('"')
    if len(parts) % 2 == 0:
        return None
    fields, cur = [], ""
    for i, part in enumerate(parts):
        if i % 2:
            cur += part
            continue
        pieces = part.split(",")
        cur += pieces[0]
        for p in pieces[1:]:
            fields.append(cur)
            cur = p
    fields.append(cur)
    return fields


def volts_to_mv(tok):
    x = float(tok) * 1000.0
    if x != x or x in (float("inf"), float("-inf")):
        raise SystemExit(f"VERIFY FAILED: non-finite cell value {tok!r}")
    mv = int(round(x))
    return mv, abs(x - mv) <= 1e-6


def derive(raw, a, vehicle, dropped):
    starts = [m.start() + 1 for m in ROW_START.finditer(raw)]
    chunks = [raw[starts[i]:starts[i + 1]].decode("ascii").rstrip("\n") for i in range(len(starts) - 1)]
    rows = [split_fields(c) for c in chunks]
    first_date = chunks[0].split(",", 2)[1][:10]
    last_date = chunks[-1].split(",", 2)[1][:10]
    days = {}
    for f in rows:
        if f is None or len(f) != 17:
            continue
        if f[9] == "" and f[10] == "":
            continue
        cells = f[9].replace("[", " ").replace("]", " ").split()
        if f[10] != "102.0" or len(cells) != 102:
            continue
        conv = [volts_to_mv(t) for t in cells]
        mv = [v for v, _ in conv]
        if any(v and (v < 2000 or v > 4000) for v in mv):
            continue
        if not all(ex for _, ex in conv):
            raise SystemExit(f"VERIFY FAILED: kept frame at {f[1]} is off the 1 mV lattice")
        d = f[1][:10]
        if d == first_date or d == last_date:
            continue
        days.setdefault(d, []).append((f[1], "\x1f".join(f[1:]), mv))
    out = {}
    for d in sorted(days):
        seen, kept = set(), []
        for ts, key, mv in days[d]:
            if key not in seen:
                seen.add(key)
                kept.append((ts, mv))
        kept = sorted(kept, key=lambda x: x[0])
        vals = [v for _, mv in kept for v in mv]
        cnt = collections.Counter(vals)
        share = cnt.most_common(1)[0][1] / len(vals)
        if len(kept) < a.min_frames or len(cnt) < a.min_distinct or share >= a.max_top_share:
            dropped.add((vehicle, d))
            continue
        out[d] = (struct.pack("<%dH" % len(vals), *vals), len(kept), cnt, share, vals)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--windows", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--min-frames", type=int, required=True)
    ap.add_argument("--min-distinct", type=int, required=True)
    ap.add_argument("--max-top-share", type=float, required=True)
    ap.add_argument("--min-samples", type=int, required=True)
    a = ap.parse_args()
    root = a.data_root
    fail = []

    index = [json.loads(l) for l in open(os.path.join(root, "index", a.dataset_id, "samples.jsonl"))]
    by_key = {(r["vehicle"], r["date"]): r for r in index}
    if len(by_key) != len(index):
        fail.append("duplicate (vehicle, date) in index")

    derived_keys, dropped, ratios = set(), set(), []
    for line in open(a.windows):
        if line.startswith("#") or not line.strip():
            continue
        f = line.rstrip("\n").split("\t")
        vehicle, length = int(f[0]), int(f[5])
        raw = open(os.path.join(root, "downloads", a.dataset_id, "windows", f"vehicle{vehicle}.window.csv"), "rb").read()
        if len(raw) != length:
            fail.append(f"vehicle{vehicle}: window size {len(raw)} != {length}")
            continue
        for d, (data, nframes, cnt, share, vals) in derive(raw, a, vehicle, dropped).items():
            derived_keys.add((vehicle, d))
            r = by_key.get((vehicle, d))
            if r is None:
                fail.append(f"vehicle{vehicle} {d}: derived sample missing from index")
                continue
            path = os.path.join(root, r["sample_path"])
            disk = open(path, "rb").read()
            if disk != data:
                fail.append(f"{r['sample_path']}: bytes differ from re-derivation")
            if hashlib.sha256(data).hexdigest() != r["sha256"]:
                fail.append(f"{r['sample_path']}: sha256 differs from index")
            nz = [v for v in vals if v]
            expect = {"dataset_id": a.dataset_id, "series_id": SERIES_ID, "numeric_kind": "uint",
                      "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                      "sample_size_bytes": len(data), "value_count": len(vals),
                      "frame_count": nframes, "cells_per_frame": 102,
                      "zero_count": len(vals) - len(nz), "max_mv": max(vals),
                      "min_nonzero_mv": min(nz) if nz else 0, "distinct_values": len(cnt)}
            for k, v in expect.items():
                if r.get(k) != v:
                    fail.append(f"{r['sample_path']}: index {k}={r.get(k)!r} expected {v!r}")
            if r["value_count"] != 102 * r["frame_count"]:
                fail.append(f"{r['sample_path']}: value_count is not 102 x frames")
            if len(cnt) < 2 or share >= 0.8:
                fail.append(f"{r['sample_path']}: degenerate (distinct={len(cnt)} top_share={share:.3f})")
            if max(vals) > 4000 or (nz and min(nz) < 2000):
                fail.append(f"{r['sample_path']}: value outside [2000,4000] mV")
            ratios.append(len(data) / len(zlib.compress(data, 6)))
    if set(by_key) != derived_keys:
        fail.append(f"index has {len(set(by_key) - derived_keys)} samples not re-derived")

    sdir = os.path.join(root, "samples", a.dataset_id, SERIES_ID)
    on_disk = {os.path.join("samples", a.dataset_id, SERIES_ID, n) for n in os.listdir(sdir)}
    if on_disk != {r["sample_path"] for r in index}:
        fail.append("sample directory contents differ from index")

    dd = set()
    for line in list(open(os.path.join(root, "filtered", a.dataset_id, "dropped_days.tsv")))[1:]:
        f = line.split("\t")
        dd.add((int(f[0]), f[1]))
    if dd != dropped:
        fail.append(f"dropped_days.tsv differs from re-derivation ({len(dd)} vs {len(dropped)})")

    m = tomllib.load(open(a.manifest, "rb"))
    s = [x for x in m["series"] if x["id"] == SERIES_ID][0]
    total = sum(r["sample_size_bytes"] for r in index)
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail.append(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
    if len(index) < a.min_samples:
        fail.append(f"only {len(index)} samples (< {a.min_samples})")
    vc = sorted(r["value_count"] for r in index)
    if vc and vc[len(vc) // 2] < 1000:
        fail.append("median sample below 1,000 values")

    ratios.sort()
    if ratios:
        q = lambda p: ratios[min(len(ratios) - 1, int(p * len(ratios)))]
        print(f"zlib-6 ratio spread: min={ratios[0]:.2f} p10={q(0.1):.2f} median={q(0.5):.2f} "
              f"p90={q(0.9):.2f} max={ratios[-1]:.2f}")
    print(f"samples={len(index)} vehicles={len({k[0] for k in by_key})} bytes={total} "
          f"values={sum(vc)} dropped_days={len(dropped)}")
    if fail:
        for x in fail[:50]:
            print("VERIFY FAILED:", x)
        raise SystemExit(1)
    print("verify=ok")


if __name__ == "__main__":
    main()
