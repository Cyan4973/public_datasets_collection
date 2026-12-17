#!/usr/bin/env python3
"""Build Voyager 2 PRA high-rate (Neptune) 921.6 kHz and 307.2 kHz channel samples.

usage: build.py <recipe_dir> <data_root>

For each pinned frame (sources.tsv): read the 1,280,028-byte DAT, check the
28-byte header (VG2, 921600/614400/614400/307200 Hz, 200 kHz), take the
F1_F2_TIME_SERIES (bytes 28..640027, 400 rows x 400 big-endian uint16 pairs)
and F3_F4_TIME_SERIES (bytes 640028..1280027), de-interleave, and write

  F1 (921.6 kHz, first 24 s)  -> pra_f1_921khz_mb_u16/<product>.u16
  F4 (307.2 kHz, second 24 s) -> pra_f4_307khz_mb_u16/<product>.u16

as raw little-endian uint16, row-major [400 lines, 400 samples]. Zero (no
data) is kept verbatim. A channel sample is not emitted when zero >= 50 % of
its values, any one value >= 80 %, or fewer than 16 distinct values occur.
F2/F3 (the 614.4 kHz pair) are not emitted (see README).
"""
import collections
import hashlib
import json
import os
import struct
import sys
from array import array

DATASET_ID = "nasa_pds_voyager2_pra_highrate_flux_u16"
DAT_SIZE = 1280028
FREQS = (921600, 614400, 614400, 307200)
ROWS = COLS = 400
N = ROWS * COLS
VALID_MIN, VALID_MAX = 1300, 9000
# series_id -> (byte offset of the pair object, pair slot 0/1, channel label, frequency Hz)
SERIES = {
    "pra_f1_921khz_mb_u16": (28, 0, "F1", 921600),
    "pra_f4_307khz_mb_u16": (640028, 1, "F4", 307200),
}


def keep_rule(counts):
    """Shared emission rule (re-implemented in verify.py)."""
    zero = counts.get(0, 0)
    top = max(counts.values())
    if zero * 2 >= N:
        return "zero_fraction_ge_0.5"
    if top * 5 >= N * 4:
        return "single_value_ge_0.8"
    if len(counts) < 16:
        return "distinct_lt_16"
    return None


def decode_channel(data, offset, slot):
    vals = array("H", data[offset:offset + 4 * N])
    if sys.byteorder == "little":
        vals.byteswap()  # big-endian source -> native
    return vals[slot::2]


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID, "frames")
    sample_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in [index_dir, filt_dir] + [os.path.join(sample_root, s) for s in SERIES]:
        os.makedirs(d, exist_ok=True)
    for s in SERIES:  # rebuild from scratch: drop stale samples
        for f in os.listdir(os.path.join(sample_root, s)):
            os.remove(os.path.join(sample_root, s, f))

    rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(recipe_dir, "sources.tsv"), encoding="ascii")]
    header, rows = rows[0], rows[1:]
    col = {k: i for i, k in enumerate(header)}
    index_rows = []
    dropped = []
    level_union = {s: collections.Counter() for s in SERIES}
    zero_total = {s: 0 for s in SERIES}
    oor_total = {s: 0 for s in SERIES}
    for r in rows:
        product, start = r[col["product_id"]], r[col["start_time"]]
        data = open(os.path.join(dl, product + ".DAT"), "rb").read()
        if len(data) != DAT_SIZE:
            raise SystemExit(f"{product}: size {len(data)}")
        sc = data[7]
        freqs = struct.unpack(">IIII", data[11:27])
        if sc != 2 or freqs != FREQS or data[27] != 200:
            raise SystemExit(f"{product}: unexpected header {sc} {freqs} {data[27]}")
        for sid, (offset, slot, label, freq) in SERIES.items():
            ch = decode_channel(data, offset, slot)
            assert len(ch) == N
            counts = collections.Counter(ch)
            reason = keep_rule(counts)
            if reason:
                dropped.append({"product_id": product, "series_id": sid, "reason": reason,
                                "zero_count": counts.get(0, 0), "distinct": len(counts)})
                continue
            out = array("H", ch)
            if sys.byteorder == "big":
                out.byteswap()
            payload = out.tobytes()
            rel = f"samples/{DATASET_ID}/{sid}/{product}.u16"
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            nonzero = [v for v in counts if v]
            oor = sum(c for v, c in counts.items() if v and (v < VALID_MIN or v > VALID_MAX))
            level_union[sid].update(counts)
            zero_total[sid] += counts.get(0, 0)
            oor_total[sid] += oor
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": N,
                "shape": [ROWS, COLS],
                "product_id": product,
                "start_time": start,
                "source_channel": label,
                "center_frequency_hz": freq,
                "bandwidth_khz": 200,
                "zero_count": counts.get(0, 0),
                "out_of_valid_range_count": oor,
                "min_nonzero": min(nonzero),
                "max": max(counts),
                "distinct_values": len(counts),
                "top_value_fraction": round(max(counts.values()) / N, 6),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
    index_rows.sort(key=lambda x: (x["series_id"], x["start_time"]))
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    summary = {"frames": len(rows), "dropped": dropped, "series": {}}
    for sid in SERIES:
        sel = [x for x in index_rows if x["series_id"] == sid]
        levels = sorted(v for v in level_union[sid] if v)
        steps = collections.Counter(b - a for a, b in zip(levels, levels[1:]))
        total = sum(level_union[sid].values())
        summary["series"][sid] = {
            "sample_count": len(sel),
            "total_size_bytes": sum(x["sample_size_bytes"] for x in sel),
            "value_count": total,
            "zero_fraction": round(zero_total[sid] / total, 6) if total else None,
            "out_of_valid_range_values": oor_total[sid],
            "distinct_nonzero_levels_overall": len(levels),
            "per_sample_distinct_min_median_max": (
                [min(x["distinct_values"] for x in sel),
                 sorted(x["distinct_values"] for x in sel)[len(sel) // 2],
                 max(x["distinct_values"] for x in sel)] if sel else None),
            "nonzero_min_max": [levels[0], levels[-1]] if levels else None,
            "adjacent_level_step_histogram_top20": sorted(steps.items(), key=lambda kv: -kv[1])[:20],
            "top_values": [[v, c] for v, c in level_union[sid].most_common(5)],
        }
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="ascii") as fh:
        json.dump(summary, fh, indent=1)
    for sid, s in summary["series"].items():
        print(f"series={sid} samples={s['sample_count']} bytes={s['total_size_bytes']} "
              f"zero_fraction={s['zero_fraction']} levels={s['distinct_nonzero_levels_overall']} "
              f"range={s['nonzero_min_max']} oor={s['out_of_valid_range_values']}")
    print(f"dropped channel-samples: {len(dropped)}")
    for d in dropped:
        print(f"  dropped {d}")


if __name__ == "__main__":
    main()
