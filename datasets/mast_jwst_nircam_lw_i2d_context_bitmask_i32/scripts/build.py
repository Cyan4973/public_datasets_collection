#!/usr/bin/env python3
"""Decode the local CON range pieces of the pinned NIRCam LW i2d mosaics into raw little-endian
int32 context-bitmask planes, one sample per mosaic, plus samples.jsonl and ingest_stats.json.

Local files only: $DATA_DIR/downloads/<id>/pieces/<file stem>/{h_<offset>.bin, con.bin}.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_payload as cp  # noqa: E402
import i2d_fits as fx  # noqa: E402

FILL_WARN = 0.80


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    sources_path = recipe / "sources.tsv"
    sources = fx.read_sources(sources_path)
    piece_root = data / "downloads" / fx.DATASET_ID / "pieces"
    out_dir = data / "samples" / fx.DATASET_ID / fx.SERIES_ID
    index_dir = data / "index" / fx.DATASET_ID
    filt_dir = data / "filtered" / fx.DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i32"):
        old.unlink()

    rows = []
    seen_sha: dict[str, str] = {}
    programs: set[str] = set()
    for src in sources:
        name = src["filename"]
        stem = name[:-len(".fits")]
        res = cp.check_file(piece_root / stem, sources_path, name)
        if res["sha256"] in seen_sha:
            raise SystemExit(f"duplicate CON plane: {name} == {seen_sha[res['sha256']]}")
        seen_sha[res["sha256"]] = name
        if src["program"] in programs:
            raise SystemExit(f"program {src['program']} appears twice")
        programs.add(src["program"])
        le = fx.be_to_le_int32(res["raw"])
        st = res["stats"]
        sample_rel = f"samples/{fx.DATASET_ID}/{fx.SERIES_ID}/{stem.replace('_i2d', '')}_con.i32"
        (data / sample_rel).write_bytes(le)
        n1, n2 = int(src["naxis1"]), int(src["naxis2"])
        row = {
            "dataset_id": fx.DATASET_ID,
            "series_id": fx.SERIES_ID,
            "sample_path": sample_rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(le),
            "value_count": n1 * n2,
            "shape": [n2, n1],
            "axes": ["mosaic_row_y", "mosaic_column_x"],
            "source_file": name,
            "source_version_id": src["version_id"],
            "con_sha256_big_endian": res["sha256"],
            "program": src["program"],
            "observation": src["observation"],
            "filter": src["filter"],
            "pupil": src["pupil"],
            "module": src["module"],
            "n_inputs": int(src["n_inputs"]),
            "ndriz": int(src["ndriz"]),
            "date_obs": src["date_obs"],
            "cal_ver": src["cal_ver"],
            "crds_ctx": src["crds_ctx"],
            "min": st["min"],
            "max": st["max"],
            "max_unsigned": st["max_unsigned"],
            "distinct_words": st["distinct"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "nonzero_fraction": round(st["nonzero_fraction"], 6),
            "top_value": st["top_value"],
            "top_fraction": round(st["top_fraction"], 6),
            "bits_used": st["bits_used"],
            "highest_bit": st["highest_bit"],
        }
        rows.append(row)
        warn = " FILL_WARNING" if st["top_fraction"] >= FILL_WARN else ""
        print(f"sample {sample_rel} {n1}x{n2} inputs={src['n_inputs']} min={st['min']} max={st['max']} "
              f"distinct={st['distinct']} zero={st['zero_fraction']:.4f} top={st['top_value']:#x}:"
              f"{st['top_fraction']:.4f} bits={st['bits_used']}{warn}", flush=True)
    if len(rows) < 14:
        raise SystemExit(f"only {len(rows)} samples")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    summary = {
        "dataset_id": fx.DATASET_ID,
        "series_id": fx.SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "total_values": total_values,
        "programs": sorted(programs),
        "n_inputs": sorted(r["n_inputs"] for r in rows),
        "filters": sorted(r["filter"] for r in rows),
        "cal_ver": sorted({r["cal_ver"] for r in rows}),
        "zero_fraction_range": [min(r["zero_fraction"] for r in rows), max(r["zero_fraction"] for r in rows)],
        "top_fraction_max": max(r["top_fraction"] for r in rows),
        "fill_warnings": sum(1 for r in rows if r["top_fraction"] >= FILL_WARN),
        "negative_word_samples": sum(1 for r in rows if r["min"] < 0),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"build ok samples={len(rows)} values={total_values} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except fx.I2DError as exc:
        print(f"build failed: {exc}", file=sys.stderr)
        sys.exit(3)
