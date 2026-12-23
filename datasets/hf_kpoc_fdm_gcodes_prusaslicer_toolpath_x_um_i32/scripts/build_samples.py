#!/usr/bin/env python3
"""Build one little-endian int32 sample (X target in micrometres of every
absolute-mode G0/G1 move, program order) per selected PrusaSlicer G-code."""
import argparse
import array
import hashlib
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fdm_tool  # noqa: E402
import gcode_x  # noqa: E402

DATASET_ID = "hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32"
SERIES_ID = "fdm_gcode_toolpath_x_um_i32"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--selection", required=True)
    ap.add_argument("--gcode-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    rows = [r for r in fdm_tool.read_selection(a.selection) if r["status"] == "selected"]
    if not rows:
        raise SystemExit("FATAL: no selected members")
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    index = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "skipped_relative_x": 0,
              "gcode_bytes": 0, "g0g1_lines": 0}
    for r in rows:
        stem = f"{r['shard'][:-4]}__{r['model_id']}"
        gpath = os.path.join(a.gcode_dir, stem + ".gcode")
        with open(gpath, "rb") as f:
            data = f.read()
        if len(data) != int(r["size"]):
            raise SystemExit(f"FATAL: size mismatch {gpath}")
        gsha = hashlib.sha256(data).hexdigest()
        if r["gcode_sha256"] and gsha != r["gcode_sha256"]:
            raise SystemExit(f"FATAL: sha256 mismatch {gpath}")
        with open(os.path.join(a.gcode_dir, stem + ".settings.json"), encoding="utf-8") as f:
            settings = json.load(f)
        try:
            vals, st = gcode_x.extract_x(data)
        except gcode_x.GcodeError as exc:
            raise SystemExit(f"FATAL: {r['member']}: {exc}")
        if len(set(vals)) < 2:
            raise SystemExit(f"FATAL: constant or empty X stream in {r['member']}")
        arr = array.array("i", vals)
        if arr.itemsize != 4:
            raise SystemExit("FATAL: array('i') is not 4 bytes on this host")
        if sys.byteorder != "little":
            arr.byteswap()
        payload = arr.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".bin")
        with open(os.path.join(a.data_root, rel), "wb") as f:
            f.write(payload)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(set(vals)),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "model_id": r["model_id"],
            "shard_file": r["shard"],
            "tar_member": r["member"],
            "license": r["license"],
            "source_url": r["source_url"],
            "gcode_size_bytes": len(data),
            "gcode_sha256": gsha,
            "slicer_header": st["header"],
            "g0g1_lines": st["g0g1_lines"],
            "skipped_relative_x": st["skipped_relative_x"],
            "printer_profile": settings.get("printer_profile"),
            "nozzle_diameter_mm": settings.get("nozzle_diameter_mm"),
            "layer_height_mm": settings.get("layer_height_mm"),
            "fill_density_pct": settings.get("fill_density_pct"),
            "filament_type": settings.get("filament_type"),
            "supports_enabled": settings.get("supports_enabled"),
        })
        totals["samples"] += 1
        totals["values"] += len(vals)
        totals["bytes"] += len(payload)
        totals["skipped_relative_x"] += st["skipped_relative_x"]
        totals["gcode_bytes"] += len(data)
        totals["g0g1_lines"] += st["g0g1_lines"]
        print(f"{stem} values={len(vals)} min={min(vals)} max={max(vals)} "
              f"distinct={len(set(vals))} rel_skipped={st['skipped_relative_x']} "
              f"profile={settings.get('printer_profile')}", flush=True)

    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index)
    n = len(counts)
    totals["median_values"] = (counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2)
    totals["min_values"] = counts[0]
    totals["max_values"] = counts[-1]
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(totals, f, indent=2, sort_keys=True)
    print("build_totals " + json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
