#!/usr/bin/env python3
"""Build melt-pool camera frame samples from the downloaded member prefixes.

For each of the 250 layers in sources.tsv:
  * decode the member prefix (local header check, pure-stdlib Deflate64,
    big-endian ImageJ TIFF header, central-directory size identity);
  * candidate frames are the TIFF stack indices k = 12, 37, 62, ..., 987
    (k % 25 == 12, k < 1000): 40 per layer, 2.5 ms apart at the 10 kHz
    camera rate, so consecutive kept frames are not near-duplicates;
  * a candidate is dropped as a laser-off frame when its maximum pixel value
    is below 20 (the camera then shows only the dark, FPGA-thresholded field);
  * each kept frame is written unchanged as 14,400 raw uint8 bytes
    (row-major 120x120, top row first) to
    samples/<id>/mpm_meltpool_frame_u8/L####_f######.bin.

Writes index/<id>/samples.jsonl and filtered/<id>/build_stats.json.
Usage: build.py DATA_ROOT RECIPE_DIR
"""

import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import member  # noqa: E402

DATASET_ID = "nist_ammt_overhang_x16_meltpool_camera_u8"
SERIES_ID = "mpm_meltpool_frame_u8"
WINDOW = 1000
STRIDE = 25
OFFSET = 12
LASER_ON_MIN_MAX = 20
F = member.FRAME_BYTES


def main(argv):
    data_root, recipe_dir = argv[1], argv[2]
    sources = member.load_sources(os.path.join(recipe_dir, "sources.tsv"))
    if sorted(sources) != list(range(1, 251)):
        raise SystemExit("FATAL: sources.tsv must list layers 1..250")
    mem_dir = os.path.join(data_root, "downloads", DATASET_ID, "members")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (os.path.join(data_root, "samples", DATASET_ID), index_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    os.makedirs(sample_dir)
    os.makedirs(index_dir)
    os.makedirs(filt_dir, exist_ok=True)

    rows = []
    per_layer = []
    hist = [0] * 256
    dropped_total = 0
    seen = {}
    for layer in range(1, 251):
        row = sources[layer]
        path = os.path.join(mem_dir, "MPMcamera_L%04d.prefix" % layer)
        with open(path, "rb") as f:
            prefix = f.read()
        g, out, info = member.decode(prefix, row)
        if g["complete_frames"] < WINDOW:
            raise SystemExit("FATAL: layer %d decodes only %d complete frames (< %d)" % (layer, g["complete_frames"], WINDOW))
        kept = dropped = 0
        for k in range(OFFSET, WINDOW, STRIDE):
            fr = member.frame(out, g, k)
            mx = max(fr)
            if mx < LASER_ON_MIN_MAX:
                dropped += 1
                continue
            mn = min(fr)
            if mn == mx:
                raise SystemExit("FATAL: constant laser-on frame layer %d k %d" % (layer, k))
            for v in range(256):
                c = fr.count(v)
                if c:
                    hist[v] += c
            digest = hashlib.sha256(fr).hexdigest()
            if digest in seen:
                raise SystemExit("FATAL: duplicate frame bytes layer %d k %d == %s" % (layer, k, seen[digest]))
            seen[digest] = "L%04d_f%06d" % (layer, k)
            name = "L%04d_f%06d.bin" % (layer, k)
            with open(os.path.join(sample_dir, name), "wb") as f:
                f.write(fr)
            zeros = fr.count(0)
            sat = fr.count(255)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": F,
                "value_count": F,
                "shape": [member.FRAME_H, member.FRAME_W],
                "axes": ["image_y", "image_x"],
                "layer": layer,
                "tiff_frame_index": k,
                "source_member": row["member_name"],
                "source_zip": row["zip_name"],
                "min": mn,
                "max": mx,
                "zero_fraction": round(zeros / F, 6),
                "saturated_fraction": round(sat / F, 6),
                "sha256": digest,
            })
            kept += 1
        dropped_total += dropped
        per_layer.append({"layer": layer, "images": g["images"], "strip0": g["strip0"],
                          "complete_frames_decoded": g["complete_frames"], "kept": kept,
                          "dropped_laser_off": dropped, "prefix_bytes": len(prefix),
                          "deflate64_symbols": info["stats"]})
        print("layer %3d images=%6d strip0=%7d decoded_frames=%5d kept=%2d dropped=%d"
              % (layer, g["images"], g["strip0"], g["complete_frames"], kept, dropped), flush=True)

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(hist)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "rule": {"window_frames": WINDOW, "stride": STRIDE, "offset": OFFSET,
                 "laser_on_min_max": LASER_ON_MIN_MAX},
        "layers": len(per_layer), "samples": len(rows), "dropped_laser_off": dropped_total,
        "total_bytes": len(rows) * F,
        "zero_fraction": round(hist[0] / total, 6),
        "saturated_fraction": round(hist[255] / total, 6),
        "fraction_1_to_9": round(sum(hist[1:10]) / total, 6),
        "fraction_10_to_254": round(sum(hist[10:255]) / total, 6),
        "value_histogram": hist,
        "per_layer": per_layer,
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("samples=%d bytes=%d dropped_laser_off=%d zero_fraction=%.4f saturated_fraction=%.5f"
          % (len(rows), len(rows) * F, dropped_total, stats["zero_fraction"], stats["saturated_fraction"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
