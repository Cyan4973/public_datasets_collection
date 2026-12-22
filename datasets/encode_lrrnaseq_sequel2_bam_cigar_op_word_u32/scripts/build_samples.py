#!/usr/bin/env python3
"""Build one little-endian uint32 CIGAR-word sample per pinned ENCODE BAM prefix.

Usage: build_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bamcigar  # noqa: E402

DATASET_ID = "encode_lrrnaseq_sequel2_bam_cigar_op_word_u32"
SERIES_ID = "bam_cigar_op_word_u32"
PREFIX_BYTES = 8388608
MIN_WORDS = 20000
OPS = "MIDNSHP=X"


def main() -> None:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    rows = [l.rstrip("\n").split("\t") for l in (recipe / "sources.tsv").read_text().splitlines()]
    cols, rows = rows[0], rows[1:]
    dl = root / "downloads" / DATASET_ID / "prefix"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u32"):
        old.unlink()

    index = []
    stats = {}
    excluded = {}
    for r in rows:
        src = dict(zip(cols, r))
        acc = src["accession"]
        path = dl / f"{acc}.bam.prefix"
        data = path.read_bytes()
        if len(data) != PREFIX_BYTES:
            raise SystemExit(f"FATAL: {path} has {len(data)} bytes, expected {PREFIX_BYTES}")
        words, st = bamcigar.extract(data)
        n = len(words)
        top = 0
        if n:
            counts: dict = {}
            for w in words:
                counts[w] = counts.get(w, 0) + 1
            top = max(counts.values())
            st["distinct_words"] = len(counts)
        st["top_word_fraction"] = top / n if n else 1.0
        st["words_gt_65535"] = sum(1 for w in words if w > 65535)
        stats[acc] = st
        why = None
        if n < MIN_WORDS:
            why = f"only {n} kept words (< {MIN_WORDS})"
        elif st["top_word_fraction"] >= 0.8:
            why = f"top word fills {st['top_word_fraction']:.3f}"
        if why:
            excluded[acc] = why
            print(f"exclude {acc}: {why}")
            continue
        payload = struct.pack(f"<{n}I", *words)
        sample = out_dir / f"{acc}.u32"
        sample.write_bytes(payload)
        ops = st["op_counts"]
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "min": min(words),
            "max": max(words),
            "accession": acc,
            "experiment": src["experiment"],
            "biosample_term_name": src["biosample_term_name"],
            "biosample_classification": src["biosample_classification"],
            "records_kept": st["records_kept"],
            "first_kept_record": st["first_kept"],
            "last_kept_record": st["last_kept"],
            "bgzf_bytes_used": st["bgzf_bytes_used"],
            "op_counts": {OPS[i]: ops[i] for i in range(9) if ops[i]},
            "words_gt_65535": st["words_gt_65535"],
            "distinct_words": st["distinct_words"],
        })
        mix = " ".join(f"{OPS[i]}={ops[i] / n:.3f}" for i in range(9) if ops[i])
        print(f"{acc} {src['biosample_term_name'][:28]:28s} words={n} records={st['records_kept']} "
              f"first={st['first_kept']} >65535={st['words_gt_65535'] / n:.3f} {mix}")

    with (idx_dir / "samples.jsonl").open("w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps({"per_file": stats, "excluded": excluded}, indent=1, sort_keys=True))
    tot_v = sum(r["value_count"] for r in index)
    tot_b = sum(r["sample_size_bytes"] for r in index)
    agg = [sum(stats[a]["op_counts"][i] for a in stats if a not in excluded) for i in range(9)]
    print(f"built {len(index)} samples, excluded {len(excluded)}, values={tot_v}, bytes={tot_b}")
    print("aggregate op mix: " + " ".join(f"{OPS[i]}={agg[i] / max(tot_v, 1):.4f}" for i in range(9) if agg[i]))
    print("records dropped: unmapped=%d nonprimary_ref=%d; kept secondary=%d supplementary=%d cg_tag=%d" % tuple(
        sum(stats[a][k] for a in stats) for k in ("dropped_unmapped", "dropped_nonprimary_ref", "kept_secondary",
                                                  "kept_supplementary", "cg_tag_records")))


if __name__ == "__main__":
    main()
