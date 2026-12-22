#!/usr/bin/env python3
"""Build: one uint8 sample per selected bag chunk = the first non-degenerate
/flir/adk/image_thermal frame (sensor_msgs/Image mono8 640x512) of that chunk,
written unchanged (row-major, 327,680 bytes)."""
import argparse
import hashlib
import json
import math
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adk_bag as A  # noqa: E402

DATASET_ID = "ucr_citrusfarm_flir_adk_thermal_agc_frames_u8"
SERIES_ID = "adk_thermal_agc_u8"
STRIDE = 26
MAX_SKIPPED_CHUNKS = 8


def entropy(hist):
    n = float(sum(hist))
    return -sum(x / n * math.log2(x / n) for x in hist if x)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)

    pins = []
    with open(os.path.join(a.recipe_dir, "scripts", "bags.tsv")) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                pins.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    indexes = []
    for p in pins:
        stem = os.path.basename(p["key"])[:-4]
        with open(os.path.join(dl, "index", stem + ".json")) as f:
            ix = json.load(f)
        if (ix["size"], ix["index_pos"], ix["chunk_count"], ix["thermal_conn"]) != (
                int(p["size"]), int(p["index_pos"]), int(p["chunk_count"]), int(p["thermal_conn"])):
            sys.exit("FATAL: index JSON of %s disagrees with pins" % p["key"])
        indexes.append(ix)
    rows = A.plan_chunks(indexes, STRIDE)
    with open(os.path.join(dl, "plan.tsv")) as f:
        f.readline()
        disk = [tuple(line.rstrip("\n").split("\t")) for line in f if line.strip()]
    if [tuple(map(str, r)) for r in rows] != disk:
        sys.exit("FATAL: recomputed plan differs from downloads plan.tsv")

    shutil.rmtree(out_dir, ignore_errors=True)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    index_rows = []
    skipped_chunks = []
    skipped_frames = []
    session_hist = {}
    seq_counts = {}
    prev_by_bag = {}
    near_dup = []
    for seq, bag, cidx, start, end, conn in rows:
        stem = os.path.basename(bag)[:-4]
        name = "%s_%s_c%05d" % (seq, stem, cidx)
        path = os.path.join(dl, "chunks", name + ".chunk")
        with open(path, "rb") as f:
            buf = f.read()
        if len(buf) != end - start + 1:
            sys.exit("FATAL: %s size %d != %d" % (path, len(buf), end - start + 1))
        try:
            img, t, k, nthermal, nmsgs, st, skipped = A.select_frame(buf, conn)
        except A.BagError as e:
            if "degenerate" in str(e):
                skipped_chunks.append({"chunk": name, "reason": str(e)})
                print("skip chunk %s: %s" % (name, e))
                continue
            raise
        for s in skipped:
            s["chunk"] = name
            skipped_frames.append(s)
        data = bytes(img["data"])
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".u8")
        with open(os.path.join(a.data_root, rel), "wb") as f:
            f.write(data)
        session = stem[4:14]  # adk_YYYY-MM-DD-...
        h = session_hist.setdefault(session, [0] * 256)
        for i, x in enumerate(st["hist"]):
            h[i] += x
        seq_counts[seq] = seq_counts.get(seq, 0) + 1
        prev = prev_by_bag.get(bag)
        if prev is not None:
            sub_a, sub_b = data[::61], prev[::61]
            near_dup.append(sum(abs(x - y) for x, y in zip(sub_a, sub_b)) / float(len(sub_a)))
        prev_by_bag[bag] = data
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "shape": [A.EXPECT_H, A.EXPECT_W],
            "sequence": seq,
            "bag": bag,
            "chunk_index": cidx,
            "chunk_pos": start,
            "frame_in_chunk": k,
            "thermal_frames_in_chunk": nthermal,
            "image_header_seq": img["seq"],
            "image_header_stamp": "%d.%09d" % img["stamp"],
            "bag_time": "%d.%09d" % t,
            "frame_id": img["frame_id"],
            "distinct_levels": st["distinct_levels"],
            "mode_fraction": round(st["mode_fraction"], 6),
            "min": st["min"],
            "max": st["max"],
            "mean": round(st["mean"], 4),
            "entropy_bits": round(entropy(st["hist"]), 4),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    if len(skipped_chunks) > MAX_SKIPPED_CHUNKS:
        sys.exit("FATAL: %d chunks had only degenerate frames" % len(skipped_chunks))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    levels = sorted(r["distinct_levels"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "planned_chunks": len(rows),
        "samples": len(index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "samples_per_sequence": seq_counts,
        "skipped_chunks_all_degenerate": skipped_chunks,
        "skipped_degenerate_frames": skipped_frames,
        "distinct_levels_min_median_max": [levels[0], levels[len(levels) // 2], levels[-1]],
        "session_histograms": session_hist,
        "session_entropy_bits": {s: round(entropy(h), 4) for s, h in session_hist.items()},
        "session_mean": {s: round(sum(i * x for i, x in enumerate(h)) / float(sum(h)), 3) for s, h in session_hist.items()},
        "consecutive_selected_frame_mad_min_median_max": (
            [round(min(near_dup), 3), round(sorted(near_dup)[len(near_dup) // 2], 3), round(max(near_dup), 3)]
            if near_dup else None),
        "consecutive_selected_frame_mad_below_2": sum(1 for x in near_dup if x < 2.0),
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("built samples=%d bytes=%d skipped_chunks=%d skipped_frames=%d per_seq=%s levels(min/med/max)=%s"
          % (len(index_rows), stats["total_bytes"], len(skipped_chunks), len(skipped_frames),
             json.dumps(seq_counts, sort_keys=True), stats["distinct_levels_min_median_max"]))
    print("session entropy=%s mean=%s near-dup MAD(min/med/max)=%s below2=%d"
          % (stats["session_entropy_bits"], stats["session_mean"],
             stats["consecutive_selected_frame_mad_min_median_max"], stats["consecutive_selected_frame_mad_below_2"]))


if __name__ == "__main__":
    try:
        main()
    except A.BagError as e:
        sys.exit("FATAL: %s" % e)
