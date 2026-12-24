#!/usr/bin/env python3
"""Build: emit the H.264 video-track stsz table of each in-regime ~medium.mp4.

Usage: build.py RECIPE_DIR DATA_DIR
"""
import collections
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nasa_mp4 import BoxError, regime_check  # noqa: E402

DATASET_ID = "nasa_images_video_medium_h264_frame_size_bytes_u32"
SERIES_ID = "h264_video_frame_size_bytes_u32"


def main():
    recipe_dir, data_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_dir, "downloads", DATASET_ID)
    items_dir = os.path.join(dl, "items")
    out_rel = os.path.join("samples", DATASET_ID, SERIES_ID)
    out_dir = os.path.join(data_dir, out_rel)
    index_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (out_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))

    with open(os.path.join(recipe_dir, "sources.tsv")) as f:
        lines = f.read().rstrip("\n").split("\n")
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:]]
    skipped = {}
    sk_path = os.path.join(dl, "skipped.tsv")
    if os.path.exists(sk_path):
        with open(sk_path) as f:
            for ln in f.read().rstrip("\n").split("\n")[1:]:
                if ln:
                    s, nid, reason = ln.split("\t")
                    skipped[s] = reason

    reasons = collections.Counter()
    heights = collections.Counter()
    rejected_heights = collections.Counter()
    seen_hash = {}
    index_rows = []
    decisions = []
    n_values = n_big = 0
    gmin, gmax = None, None
    for row in rows:
        seq = row["seq"]
        if seq in skipped:
            reasons["download_" + skipped[seq]] += 1
            decisions.append((seq, row["nasa_id"], "download_" + skipped[seq]))
            continue
        meta_path = os.path.join(items_dir, f"{seq}.json")
        if not os.path.exists(meta_path):
            raise SystemExit(f"missing download for seq={seq} ({row['nasa_id']}); run download.sh")
        with open(meta_path) as f:
            meta = json.load(f)
        if meta["etag"] != row["etag"] or meta["content_length"] != int(row["content_length"]):
            raise SystemExit(f"local item seq={seq} does not match pinned ETag/size")
        with open(os.path.join(items_dir, f"{seq}.moov"), "rb") as f:
            moov = f.read()
        with open(os.path.join(items_dir, f"{seq}.mdathead"), "rb") as f:
            mdathead = f.read()
        if hashlib.sha256(moov).hexdigest() != meta["moov_sha256"]:
            raise SystemExit(f"moov hash mismatch seq={seq}")
        try:
            ok, reason, info = regime_check(meta, moov, mdathead)
        except (BoxError, struct.error, IndexError) as exc:
            ok, reason, info = False, "malformed_moov", {"error": str(exc)}
        if ok:
            sizes = info["sizes"]
            payload = struct.pack(f"<{len(sizes)}I", *sizes)
            h = hashlib.sha256(payload).hexdigest()
            if h in seen_hash:
                ok, reason = False, "duplicate_stsz_of_" + seen_hash[h]
        if not ok:
            key = reason.split("_of_")[0] if reason.startswith("duplicate") else reason
            reasons[key] += 1
            if reason == "height":
                rejected_heights[info.get("height")] += 1
            decisions.append((seq, row["nasa_id"], reason))
            continue
        seen_hash[h] = seq
        heights[info["height"]] += 1
        decisions.append((seq, row["nasa_id"], "ok"))
        rel = os.path.join(out_rel, f"{seq}.bin")
        with open(os.path.join(data_dir, rel), "wb") as f:
            f.write(payload)
        vmin, vmax = min(sizes), max(sizes)
        big = sum(1 for x in sizes if x > 65535)
        n_values += len(sizes)
        n_big += big
        gmin = vmin if gmin is None else min(gmin, vmin)
        gmax = vmax if gmax is None else max(gmax, vmax)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload),
            "value_count": len(sizes), "min": vmin, "max": vmax,
            "values_above_65535": big, "sha256": h,
            "nasa_id": row["nasa_id"], "center": row["center"],
            "date_created": row["date_created"], "width": info["width"],
            "height": info["height"], "source_etag": row["etag"],
        })
    if not index_rows:
        raise SystemExit("no in-regime items")
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "decisions.tsv"), "w") as f:
        f.write("seq\tnasa_id\tdecision\n")
        for d in decisions:
            f.write("\t".join(d) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "pinned_items": len(rows), "accepted_items": len(index_rows),
        "rejections": dict(reasons), "accepted_heights": dict(heights),
        "rejected_heights": {str(k): v for k, v in rejected_heights.items()},
        "total_values": n_values, "total_bytes": 4 * n_values,
        "median_frames": counts[len(counts) // 2], "min_frames": counts[0], "max_frames": counts[-1],
        "values_above_65535": n_big, "fraction_above_65535": n_big / n_values,
        "min": gmin, "max": gmax,
        "accepted_centers": dict(collections.Counter(r["center"] for r in index_rows)),
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
        f.write("\n")
    print(json.dumps(stats, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
