#!/usr/bin/env python3
"""Independent verifier for hf_nmnist_atis_saccade_event_x_address_u8.

Re-derives every X-address sample from the downloaded .bin recordings with a
separate decoder (each 5-byte event read as one 40-bit big-endian integer and
the fields cut out with shifts/masks), byte-compares it with the emitted
sample, recomputes every index field, and checks the sample directory, the
manifest counts, the acceptance floors and the degeneracy rules.
"""
import hashlib
import json
import os
import sys
import tomllib

DATASET_ID = "hf_nmnist_atis_saccade_event_x_address_u8"
SERIES_ID = "atis_td_event_x_address_u8"


def decode_word_stream(data):
    """Return list of (x, y, pol, ts) tuples using a 40-bit integer view."""
    if len(data) % 5 or not data:
        raise ValueError(f"length {len(data)} not a positive multiple of 5")
    out = []
    for off in range(0, len(data), 5):
        w = int.from_bytes(data[off:off + 5], "big")
        out.append(((w >> 32) & 0xFF, (w >> 24) & 0xFF, (w >> 23) & 0x1, w & 0x7FFFFF))
    return out


def main():
    recipe_dir, root = sys.argv[1], sys.argv[2]
    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1 or len(man["series"]) != 1:
        raise SystemExit("FATAL: manifest must declare exactly the one primary series")
    ser = ser[0]
    inv = []
    with open(os.path.join(recipe_dir, "files.tsv")) as f:
        next(f)
        for ln in f:
            p, s, h = ln.rstrip("\n").split("\t")
            inv.append((p, int(s), h))
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    if len(rows) != len(inv):
        raise SystemExit(f"FATAL: index has {len(rows)} rows, inventory {len(inv)}")
    on_disk = sorted(fn for fn in os.listdir(sdir))
    expected_names = []
    total = 0
    counts = []
    gx_min, gx_max = 255, 0
    ts_anom = 0
    for (rel, size, sha), row in zip(inv, rows):
        parts = rel.split("/")
        name = "test_d%s_%s.bin" % (parts[1], parts[2].split(".")[0])
        expected_names.append(name)
        raw = open(os.path.join(dl, *parts), "rb").read()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            raise SystemExit(f"FATAL: source {rel} differs from pin")
        ev = decode_word_stream(raw)
        xs = bytes(e[0] for e in ev)
        if max(xs) > 34 or max(e[1] for e in ev) > 34:
            raise SystemExit(f"FATAL: address above 34 in {rel}")
        dec = sum(1 for i in range(1, len(ev)) if ev[i][3] < ev[i - 1][3])
        sample_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        got = open(os.path.join(root, sample_rel), "rb").read()
        if got != xs:
            raise SystemExit(f"FATAL: sample {name} differs from re-derived X stream")
        hist = [0] * 256
        for v in xs:
            hist[v] += 1
        distinct = sum(1 for c in hist if c)
        modal = max(hist) / len(xs)
        if distinct < 8 or modal > 0.5:
            raise SystemExit(f"FATAL: degenerate sample {name} distinct={distinct} modal={modal:.3f}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(xs), "value_count": len(xs),
            "min": min(xs), "max": max(xs), "distinct_values": distinct,
            "sha256": hashlib.sha256(xs).hexdigest(), "source_file": rel, "source_sha256": sha,
            "mnist_label": int(parts[1]), "mnist_test_index": int(parts[2][:5]),
            "ts_first_us": ev[0][3], "ts_last_us": ev[-1][3], "ts_decreases": dec,
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"FATAL: index field {k} for {name}: {row.get(k)!r} != {v!r}")
        total += len(xs)
        counts.append(len(xs))
        gx_min, gx_max = min(gx_min, min(xs)), max(gx_max, max(xs))
        ts_anom += dec
    if on_disk != sorted(expected_names):
        raise SystemExit("FATAL: sample directory content differs from the index")
    counts.sort()
    median = counts[len(counts) // 2]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        raise SystemExit(f"FATAL: manifest sample_count/total_size_bytes {ser['sample_count']}/"
                         f"{ser['total_size_bytes']} != realized {len(rows)}/{total}")
    if total < 10000 or median < 1000:
        raise SystemExit("FATAL: below acceptance floor")
    if gx_min == gx_max:
        raise SystemExit("FATAL: constant series")
    print(f"verify_ok samples={len(rows)} total_values={total} median={median} "
          f"min={counts[0]} max={counts[-1]} x=[{gx_min},{gx_max}] ts_decreases={ts_anom}")


if __name__ == "__main__":
    main()
