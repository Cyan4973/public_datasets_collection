#!/usr/bin/env python3
"""Build raw uint8 CTX IMAGE samples from the local pinned EDRs (no network)."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ctx  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir)
    rows = ctx.read_sources(Path(a.recipe_dir) / "sources.tsv")
    dl = root / "downloads" / ctx.DATASET_ID / "edr"
    out_dir = root / "samples" / ctx.DATASET_ID / ctx.SERIES_ID
    idx_dir = root / "index" / ctx.DATASET_ID
    filt_dir = root / "filtered" / ctx.DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()

    index, stats, dropped = [], [], []
    agg = [0] * 256
    for row in rows:
        src = dl / row["volume"] / f"{row['product_id']}.IMG"
        if not src.is_file():
            sys.exit(f"missing local file {src}; run download.sh")
        pix, lab, sha = ctx.file_check(src, row)
        lines = int(lab["IMAGE.LINES"])
        reason, hist, zero_lines = ctx.exclusion_reason(pix, lines, ctx.LINE_SAMPLES)
        if reason:
            dropped.append({"product_id": row["product_id"], "reason": reason})
            print(f"drop {row['product_id']}: {reason}")
            continue
        out = out_dir / f"{row['product_id']}.u8"
        out.write_bytes(pix)
        for v in range(256):
            agg[v] += hist[v]
        nz = [v for v in range(256) if hist[v]]
        rel = out.relative_to(root).as_posix()
        index.append({
            "dataset_id": ctx.DATASET_ID,
            "series_id": ctx.SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(pix),
            "value_count": len(pix),
            "shape": [lines, ctx.LINE_SAMPLES],
            "volume": row["volume"],
            "product_id": row["product_id"],
            "start_time": lab["START_TIME"],
            "orbit_number": int(lab["ORBIT_NUMBER"]),
            "center_latitude": float(row["center_lat"]),
            "center_longitude": float(row["center_lon"]),
            "incidence_angle": float(row["incidence"]),
            "sample_bit_mode_id": lab["SAMPLE_BIT_MODE_ID"],
            "min": nz[0],
            "max": nz[-1],
            "distinct_values": len(nz),
            "zero_lines": zero_lines,
            "source_sha256": sha,
        })
        stats.append({"product_id": row["product_id"], "distinct": len(nz),
                      "mode_share": round(max(hist) / len(pix), 4), "zero_lines": zero_lines})
        print(f"wrote {rel} lines={lines} distinct={len(nz)} min={nz[0]} max={nz[-1]} "
              f"mode_share={max(hist) / len(pix):.3f} zero_lines={zero_lines}")

    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    (filt_dir / "ingest_stats.json").write_text(json.dumps({
        "pinned_files": len(rows), "emitted": len(index), "dropped": dropped,
        "total_bytes": total, "aggregate_histogram": agg, "per_file": stats,
    }, indent=1))
    print(f"emitted {len(index)} of {len(rows)} files, {total} bytes")
    if not index:
        sys.exit("no samples emitted")


if __name__ == "__main__":
    main()
