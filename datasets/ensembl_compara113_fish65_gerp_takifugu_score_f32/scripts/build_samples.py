#!/usr/bin/env python3
"""Build float32 GERP RS samples, one per Takifugu fTakRub1.2 chromosome.

One sample = every full-resolution bedGraph item value of one chromosome
(names "1".."22"), in genomic (block, then item) order, written as the stored
IEEE-754 binary32 values in little-endian byte order.  Items are emitted as
stored (one value per item, items may span >1 bp); start/end coordinates are
validated but not emitted.  The 28 unplaced CAAJGN0200000xx.1 scaffolds are
decoded for validation and recorded as excluded; zoom levels are never read.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bigwig as bw  # noqa: E402

DATASET_ID = "ensembl_compara113_fish65_gerp_takifugu_score_f32"
SERIES_ID = "gerp_rs_score_f32"
FILE = "gerp_conservation_scores.takifugu_rubripes.fTakRub1.2.bw"
CHROMS = [str(i) for i in range(1, 23)]
EXPECTED_TOTAL_CHROMS = 50
SCAFFOLD_PREFIX = "CAAJGN0200000"
MAX_ZERO_LENGTH_ITEMS = 50  # Ensembl chunk-boundary artefacts; 30 in total observed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    src = root / "downloads" / DATASET_ID / FILE
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f32"):
        old.unlink()

    blob = src.read_bytes()
    hdr, chroms, per = bw.plan_blocks(blob)
    if not hdr["uncompress_buf_size"]:
        raise SystemExit("uncompressed bigWig not expected")
    if len(chroms) != EXPECTED_TOTAL_CHROMS:
        raise SystemExit(f"expected {EXPECTED_TOTAL_CHROMS} sequences in chrom tree, got {len(chroms)}")
    others = sorted(n for n in chroms if n not in CHROMS)
    if any(not n.startswith(SCAFFOLD_PREFIX) for n in others) or len(others) != EXPECTED_TOTAL_CHROMS - len(CHROMS):
        raise SystemExit(f"unexpected non-chromosome sequences: {others}")

    rows, excluded = [], []
    total_values = 0
    for name in CHROMS:
        cid, csize = chroms[name]
        if cid not in per:
            raise SystemExit(f"chromosome {name} has no data blocks")
        vals, st = bw.decode_chrom(blob, per[cid], cid, csize, True)
        n = len(vals)
        if st["zero_length_items"] > MAX_ZERO_LENGTH_ITEMS:
            raise SystemExit(f"chromosome {name}: {st['zero_length_items']} zero-length items (> {MAX_ZERO_LENGTH_ITEMS})")
        if n < 1000:
            raise SystemExit(f"chromosome {name}: only {n} values")
        for v in vals:
            if not math.isfinite(v):
                raise SystemExit(f"chromosome {name}: non-finite value {v}")
        if sys.byteorder != "little":
            vals.byteswap()
        raw = vals.tobytes()
        stored = array("f", raw)
        if sys.byteorder != "little":
            stored.byteswap()
        counts = collections.Counter(memoryview(raw).cast("I"))
        mode_bits, mode_n = counts.most_common(1)[0]
        mode_val = array("f", array("I", [mode_bits]).tobytes())[0]
        zero = sum(1 for v in stored if v == 0.0)
        neg = sum(1 for v in stored if v < 0.0)
        name_out = f"fTakRub1.2_chr{int(name):02d}.f32"
        path = out_dir / name_out
        path.write_bytes(raw)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, root),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "chrom": name,
            "chrom_id": cid,
            "chrom_size": csize,
            "blocks": st["blocks"],
            "first_start": st["first_start"],
            "last_end": st["last_end"],
            "covered_bp": st["covered_bp"],
            "multi_bp_items": st["multi_bp_items"],
            "zero_length_items": st["zero_length_items"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(counts),
            "zero_fraction": round(zero / n, 6),
            "negative_fraction": round(neg / n, 6),
            "mode_value": mode_val,
            "mode_fraction": round(mode_n / n, 6),
        }
        rows.append(row)
        total_values += n
        print(f"sample {name_out} chromId={cid} values={n} blocks={st['blocks']} covered_bp={st['covered_bp']} "
              f"multi_bp_items={st['multi_bp_items']} zero_len={st['zero_length_items']} distinct={len(counts)} mode={mode_val:.3f}@{mode_n / n:.4f} "
              f"min={row['min']:.3f} max={row['max']:.3f}")

    for name in others:
        cid, csize = chroms[name]
        if cid in per:
            _, st = bw.decode_chrom(blob, per[cid], cid, csize, True, keep_values=False)
            excluded.append({"chrom": name, "chrom_id": cid, "chrom_size": csize,
                             "blocks": st["blocks"], "items": st["items"],
                             "zero_length_items": st["zero_length_items"]})
        else:
            excluded.append({"chrom": name, "chrom_id": cid, "chrom_size": csize, "blocks": 0, "items": 0})

    with open(index_path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    vc = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "values": total_values,
        "bytes": 4 * total_values,
        "median_values": vc[len(vc) // 2],
        "min_values": vc[0],
        "max_values": vc[-1],
        "zero_length_items": sum(r["zero_length_items"] for r in rows),
        "excluded_scaffolds": len(excluded),
        "excluded_scaffold_items": sum(e["items"] for e in excluded),
        "excluded": excluded,
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"built samples={len(rows)} values={total_values} bytes={4 * total_values} "
          f"median_values={stats['median_values']} excluded_scaffolds={len(excluded)} "
          f"excluded_items={stats['excluded_scaffold_items']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except bw.BigWigError as exc:
        print(f"FATAL bigWig: {exc}", file=sys.stderr)
        sys.exit(1)
