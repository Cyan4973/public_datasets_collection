#!/usr/bin/env python3
"""Decode the 7 pinned KCC LASM BMPs into raw uint8 samples and write samples.jsonl."""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lasm_bmp as L  # noqa: E402

SERIES = "kcc_lasm_reflected_intensity_u8"


def main():
    data_root, selection = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", L.DATASET_ID)
    out_dir = os.path.join(data_root, "samples", L.DATASET_ID, SERIES)
    idx_dir = os.path.join(data_root, "index", L.DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", L.DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    sel = L.read_selection(selection)
    keep = {r["label"] + ".u8" for r in sel}
    for f in os.listdir(out_dir):
        if f not in keep:
            os.remove(os.path.join(out_dir, f))
    rows = []
    for r in sel:
        src = os.path.join(dl, r["file"])
        size = os.path.getsize(src)
        if not L.kb_matches(size, r["kb"]):
            raise SystemExit("size of %s does not match table" % r["file"])
        out = os.path.join(out_dir, r["label"] + ".u8")
        st = L.decode_to(src, out)
        if st["min"] == st["max"] or st["distinct_values"] < 32:
            raise SystemExit("degenerate image %s: %s" % (r["file"], st))
        if st["x_ppm"] != 50000 or st["y_ppm"] != 50000 or st["header_offset"] != 1146:
            raise SystemExit("unexpected LASM acquisition header in %s: %s" % (r["file"], st))
        row = {
            "dataset_id": L.DATASET_ID,
            "series_id": SERIES,
            "sample_path": os.path.relpath(out, data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": st["value_count"],
            "value_count": st["value_count"],
            "shape": [st["height"], st["width"]],
            "axes": ["row_top_to_bottom", "column"],
            "sample_label": r["label"],
            "depth_top_m": r["depth_m"],
            "population_index": r["population_index"],
            "source_file": r["file"],
            "source_url": r["url"],
            "source_size_bytes": size,
            "source_rows_bottom_up": st["bottom_up"],
            "pixels_per_metre": st["x_ppm"],
            "sha256": st["sha256"],
            "min": st["min"],
            "max": st["max"],
            "mean": st["mean"],
            "median": st["median"],
            "mode": st["mode"],
            "distinct_values": st["distinct_values"],
            "zero_fraction": st["zero_fraction"],
            "frac_255": st["frac_255"],
        }
        rows.append(row)
        print("built %s %dx%d mean=%.2f median=%d zero=%.6f 255=%.6f" % (
            r["label"], st["width"], st["height"], st["mean"], st["median"], st["zero_fraction"], st["frac_255"]))
    tmp = os.path.join(idx_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idx_dir, "samples.jsonl"))
    total = sum(r["sample_size_bytes"] for r in rows)
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump({"samples": len(rows), "total_size_bytes": total,
                   "per_sample": [{k: r[k] for k in ("sample_label", "depth_top_m", "shape", "mean", "median",
                                                   "zero_fraction", "frac_255", "sha256")} for r in rows]},
                  fh, indent=1, sort_keys=True)
    print("samples=%d total_size_bytes=%d" % (len(rows), total))


if __name__ == "__main__":
    main()
