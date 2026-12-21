#!/usr/bin/env python3
"""Build float32 chr22 RPM samples from range-fetched bigWig parts.

One sample = every bedGraph item value of one ENCODE total RNA-seq "plus
strand signal of unique reads" bigWig on chr22, in genomic (block, then item)
order, written as the stored IEEE-754 binary32 values in little-endian byte
order.  Interval start/end coordinates are validated but not emitted.  Every
file must fit the STAR RPM lattice (bigwig.lattice_fit).
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import sys
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bigwig as bw  # noqa: E402

DATASET_ID = "encode_total_rnaseq_star_unique_plus_signal_rpm_f32"
SERIES_ID = "rnaseq_plus_unique_rpm_chr22_f32"
CHROMS = ["chr22"]


def read_sources(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "sources.tsv", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    recipe_dir = Path(args.recipe_dir)
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f32"):
        old.unlink()

    rows, per_file = [], []
    agg_n = agg_zero = 0
    agg_mode = collections.Counter()
    for src in read_sources(recipe_dir):
        acc = src["accession"]
        d = dl / acc
        head = (d / "head.bin").read_bytes()
        index = (d / "index.bin").read_bytes()
        hdr = bw.parse_header(head)
        if not hdr["uncompress_buf_size"]:
            raise SystemExit(f"{acc}: uncompressed bigWig not expected")
        plans = bw.plan_spans(head, index, CHROMS)
        recorded = [line.split("\t") for line in (d / "spans.tsv").read_text().splitlines() if line]
        for p, rec in zip(plans, recorded, strict=True):
            if rec[0] != p["chrom"] or int(rec[3]) != p["start"] or int(rec[4]) != p["end"] - 1:
                raise SystemExit(f"{acc}: span plan disagrees with download spans.tsv")
        for p in plans:
            span = (d / f"{p['chrom']}.bin").read_bytes()
            vals, st = bw.decode_span(span, p, True)
            n = len(vals)
            if n < 1000:
                raise SystemExit(f"{acc} {p['chrom']}: only {n} values")
            fit = bw.lattice_fit(vals)  # rejects non-positive, non-finite, off-lattice
            zero = 0
            raw = vals.tobytes() if sys.byteorder == "little" else _swapped(vals)
            counts = collections.Counter(memoryview(raw).cast("I"))
            mode_bits, mode_n = counts.most_common(1)[0]
            mode_val = array("I", [mode_bits]).tobytes()
            mode_val = array("f", mode_val)[0]
            name = f"{acc}.{p['chrom']}.f32"
            path = out_dir / name
            path.write_bytes(raw)
            sha = hashlib.sha256(raw).hexdigest()
            stored = array("f", raw)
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
                "sha256": sha,
                "accession": acc,
                "experiment": src["experiment"],
                "biosample_term_name": src["biosample_term_name"],
                "biosample_classification": src["biosample_classification"],
                "chrom": p["chrom"],
                "blocks": st["blocks"],
                "first_start": st["first_start"],
                "last_end": st["last_end"],
                "covered_bp": st["covered_bp"],
                "analysis": src["analysis"],
                "rpm_step": fit["step"],
                "rpm_step_lo": fit["step_lo"],
                "rpm_step_hi": fit["step_hi"],
                "implied_unique_reads": round(fit["n_unique"]),
                "lattice_k_max": fit["k_max"],
                "min": min(stored),
                "max": max(stored),
                "distinct_values": len(counts),
                "zero_fraction": round(zero / n, 6),
                "mode_value": mode_val,
                "mode_fraction": round(mode_n / n, 6),
            }
            rows.append(row)
            per_file.append({k: row[k] for k in ("accession", "chrom", "value_count", "rpm_step",
                                                 "implied_unique_reads", "lattice_k_max", "mode_value",
                                                 "mode_fraction", "distinct_values", "max")})
            agg_n += n
            agg_zero += zero
            agg_mode[mode_val] += mode_n
            print(f"sample {name} values={n} blocks={st['blocks']} step={fit['step']:.7g} "
                  f"k_max={fit['k_max']} mode={mode_val:.5f}@{mode_n / n:.4f} distinct={len(counts)} "
                  f"max={row['max']:.3f}")

    rows.sort(key=lambda r: r["sample_path"])
    with open(index_path, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    vc = sorted(r["value_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows),
        "values": agg_n,
        "bytes": 4 * agg_n,
        "median_values": vc[len(vc) // 2],
        "min_values": vc[0],
        "max_values": vc[-1],
        "zero_fraction": round(agg_zero / agg_n, 6),
        "max_sample_mode_fraction": max(r["mode_fraction"] for r in rows),
        "max_sample_zero_fraction": max(r["zero_fraction"] for r in rows),
        "per_file": per_file,
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n")
    print(f"built samples={len(rows)} values={agg_n} bytes={4 * agg_n} median_values={stats['median_values']} "
          f"zero_fraction={stats['zero_fraction']} max_mode_fraction={stats['max_sample_mode_fraction']}")
    return 0


def _swapped(vals: array) -> bytes:
    c = array("f", vals)
    c.byteswap()
    return c.tobytes()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except bw.BigWigError as exc:
        print(f"FATAL bigWig: {exc}", file=sys.stderr)
        sys.exit(1)
