#!/usr/bin/env python3
"""Build encode_rnaseq_star_bam_template_length_i32 samples from local windows.

Usage: build_samples.py RECIPE_DIR DATA_ROOT DATA_DIR_LABEL

One sample per ENCODE BAM: the BAM TLEN (int32) of every kept alignment record
of the 8 pinned locus windows, locus by locus in targets.tsv order, records in
native coordinate-sorted file order.
"""
from __future__ import annotations

import collections
import hashlib
import json
import statistics
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bamtlen  # noqa: E402

DATASET_ID = "encode_rnaseq_star_bam_template_length_i32"
SERIES_ID = "bam_template_length_i32"
NATURAL = "encode_star_genome_bam_locus_windows"
MAX_PRIMARY_BYTES = 1_000_000_000
MAX_TOP_FRACTION = 0.8
MIN_DISTINCT = 100


def main() -> None:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    if sys.byteorder != "little":
        raise SystemExit("little-endian host required")
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i32"):
        old.unlink()

    targets = []
    for ln in (recipe / "targets.tsv").read_text().splitlines()[1:]:
        locus, chrom, start, _ = ln.split("\t")
        targets.append((int(locus), chrom, int(start)))
    sources = [ln.split("\t") for ln in (recipe / "sources.tsv").read_text().splitlines()[1:]]

    rows, excluded, per_file = [], [], []
    for acc, exp, term, brep, trep, size, md5, etag, url in sources:
        d = dl / acc
        if (d / "excluded").exists():
            excluded.append({"accession": acc, "reason": (d / "excluded").read_text().strip()})
            continue
        if not (d / "done.ok").exists():
            raise SystemExit(f"{acc}: download incomplete (no done.ok)")
        h = json.loads((d / "head.json").read_text())
        wins = {}
        for ln in (d / "windows.tsv").read_text().splitlines():
            locus, target, off, length, _stats = ln.split("\t", 4)
            wins[int(locus)] = (target, int(off), int(length))
        vals = array("i")
        win_meta = []
        prev_end = 0
        for locus, chrom, start in targets:
            target, off, length = wins[locus]
            if target != f"{chrom}:{start}":
                raise SystemExit(f"{acc}: locus {locus} target mismatch {target}")
            if off < prev_end:
                raise SystemExit(f"{acc}: locus {locus} window overlaps previous window")
            buf = (d / f"w{locus}.bin").read_bytes()
            if len(buf) != length:
                raise SystemExit(f"{acc}: w{locus}.bin size {len(buf)} != {length}")
            tgt = (h["names"].index(chrom), start)
            v, st = bamtlen.target_tlens(buf, h["lens"], tgt, off == 0, h["first_record"])
            if st["kept"] < 1000:
                raise SystemExit(f"{acc}: locus {locus} only {st['kept']} kept records")
            win_meta.append({
                "locus": locus, "target": target, "byte_offset": off, "byte_length": length,
                "bgzf_skip": st["bgzf_skip"], "sync_offset": st["sync_offset"],
                "records": st["records"], "kept": st["kept"], "secondary_kept": st["secondary_kept"],
                "first_key": st["first_key"], "last_key": st["last_key"],
            })
            vals.extend(v)
            prev_end = off + length
        n = len(vals)
        counts = collections.Counter(vals)
        top_val, top_n = counts.most_common(1)[0]
        info = {
            "accession": acc, "value_count": n, "distinct": len(counts),
            "top_value": top_val, "top_fraction": top_n / n,
            "zero_fraction": counts.get(0, 0) / n,
            "abs_gt_32767_fraction": sum(c for k, c in counts.items() if abs(k) > 32767) / n,
            "secondary_fraction": sum(w["secondary_kept"] for w in win_meta) / n,
        }
        per_file.append(info)
        if top_n / n >= MAX_TOP_FRACTION or len(counts) < MIN_DISTINCT:
            excluded.append({"accession": acc, "reason": f"degenerate top_fraction={top_n / n:.3f} distinct={len(counts)}"})
            continue
        raw = vals.tobytes()
        path = out_dir / f"{acc}.i32"
        path.write_bytes(raw)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "role": "primary",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "sample_geometry": "1d_sequence",
            "sample_rank": 1,
            "natural_record_kind": NATURAL,
            "source_format": "BAM (BGZF), coordinate-sorted, STAR 2.5.1b",
            "source_field": "BAM alignment record tlen (int32 observed template length)",
            "accession": acc,
            "experiment": exp,
            "biosample_term_name": term,
            "biological_replicates": brep,
            "technical_replicates": trep,
            "source_file_size": int(size),
            "source_md5sum": md5,
            "source_url": url,
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(counts),
            "top_value_fraction": round(top_n / n, 6),
            "zero_fraction": round(info["zero_fraction"], 6),
            "abs_gt_32767_fraction": round(info["abs_gt_32767_fraction"], 6),
            "secondary_fraction": round(info["secondary_fraction"], 6),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "windows": win_meta,
        })
        print(f"{acc} {term} values={n} distinct={len(counts)} top={top_val}:{top_n / n:.4f} "
              f">32767={info['abs_gt_32767_fraction']:.4f} secondary={info['secondary_fraction']:.4f}", flush=True)

    sizes = [r["sample_size_bytes"] for r in rows]
    values = [r["value_count"] for r in rows]
    total = sum(sizes)
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed cap")
    if len(rows) < 20:
        raise SystemExit(f"only {len(rows)} samples built")
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "sample_count": len(rows),
        "total_primary_bytes": total,
        "total_primary_values": sum(values),
        "median_values": statistics.median(values),
        "min_values": min(values),
        "max_values": max(values),
        "excluded": excluded,
        "biosamples": dict(collections.Counter(r["biosample_term_name"] for r in rows)),
        "overall_zero_fraction": sum(p["zero_fraction"] * p["value_count"] for p in per_file) / sum(p["value_count"] for p in per_file),
        "overall_abs_gt_32767_fraction": sum(p["abs_gt_32767_fraction"] * p["value_count"] for p in per_file) / sum(p["value_count"] for p in per_file),
        "overall_secondary_fraction": sum(p["secondary_fraction"] * p["value_count"] for p in per_file) / sum(p["value_count"] for p in per_file),
        "max_top_fraction": max(p["top_fraction"] for p in per_file),
        "per_file": per_file,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(f"built_samples={len(rows)} excluded={len(excluded)} primary_values={sum(values)} primary_bytes={total} "
          f"median_values={statistics.median(values)}")


if __name__ == "__main__":
    try:
        main()
    except bamtlen.BamError as exc:
        raise SystemExit(f"BAM error: {exc}")
