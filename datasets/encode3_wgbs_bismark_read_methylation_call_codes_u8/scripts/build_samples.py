#!/usr/bin/env python3
"""Build one uint8 XM call-code sample (plus a uint16 read-length auxiliary
sample) per pinned ENCODE3 WGBS experiment BAM prefix.

Usage: build_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bsxm  # noqa: E402

DATASET_ID = "encode3_wgbs_bismark_read_methylation_call_codes_u8"
PRIMARY = "xm_call_codes_u8"
AUX = "xm_read_length_u16"
PREFIX_BYTES = 2097152
EXPECTED_FILES = 45


def main() -> None:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID
    samples = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for d in (samples / PRIMARY, samples / AUX, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for d in (samples / PRIMARY, samples / AUX):
        for old in d.iterdir():
            old.unlink()

    sources = []
    with (recipe / "sources.tsv").open() as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            sources.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    if len(sources) != EXPECTED_FILES:
        raise SystemExit(f"FATAL: {len(sources)} pinned sources, expected {EXPECTED_FILES}")

    rows = []
    stats = []
    for src in sources:
        acc = src["accession"]
        path = dl / f"{acc}.prefix.bam"
        ok = dl / f"{acc}.ok"
        if not path.is_file() or not ok.is_file():
            raise SystemExit(f"FATAL: {acc}: prefix missing or not validated by download.sh")
        data = path.read_bytes()
        if len(data) != PREFIX_BYTES:
            raise SystemExit(f"FATAL: {acc}: prefix is {len(data)} bytes")
        if hashlib.sha256(data).hexdigest() != ok.read_text().strip():
            raise SystemExit(f"FATAL: {acc}: prefix sha256 differs from download-time value")
        try:
            dec = bsxm.decode_prefix(data)
        except bsxm.DecodeError as e:
            raise SystemExit(f"FATAL: {acc}: {e}")
        codes = bytes(dec.xm)
        lens = dec.read_lengths
        if not codes or sum(lens) != len(codes) or max(lens) > 65535:
            raise SystemExit(f"FATAL: {acc}: inconsistent decode")
        counts = {chr(c): codes.count(c) for c in sorted(bsxm.XM_ALPHABET) if codes.count(c)}
        p_rel = f"samples/{DATASET_ID}/{PRIMARY}/{acc}.u8"
        a_rel = f"samples/{DATASET_ID}/{AUX}/{acc}.u16"
        (data_root / p_rel).write_bytes(codes)
        aux_bytes = struct.pack(f"<{len(lens)}H", *lens)
        (data_root / a_rel).write_bytes(aux_bytes)
        common = {
            "dataset_id": DATASET_ID,
            "endianness": "little",
            "source_accession": acc,
            "experiment": src["experiment"],
            "biosample_term_name": src["biosample_term_name"],
            "biosample_classification": src["biosample_classification"],
            "mapped_read_length": int(src["mapped_read_length"]),
            "reads": len(lens),
        }
        rows.append({
            **common,
            "series_id": PRIMARY,
            "role": "primary",
            "sample_path": p_rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "element_size_bytes": 1,
            "sample_size_bytes": len(codes),
            "value_count": len(codes),
            "min": min(codes),
            "max": max(codes),
            "code_counts": counts,
            "sha256": hashlib.sha256(codes).hexdigest(),
        })
        rows.append({
            **common,
            "series_id": AUX,
            "role": "auxiliary",
            "sample_path": a_rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "element_size_bytes": 2,
            "sample_size_bytes": len(aux_bytes),
            "value_count": len(lens),
            "min": min(lens),
            "max": max(lens),
            "sha256": hashlib.sha256(aux_bytes).hexdigest(),
        })
        top = max(counts.values()) / len(codes)
        stats.append({
            "accession": acc,
            "experiment": src["experiment"],
            "biosample": src["biosample_term_name"],
            "reads": len(lens),
            "codes": len(codes),
            "bgzf_blocks": dec.blocks,
            "complete_block_bytes": dec.complete_block_bytes,
            "inflated_bytes": dec.inflated_bytes,
            "records_end": dec.records_end,
            "dropped_tail_inflated_bytes": dec.inflated_bytes - dec.records_end,
            "read_length_min": min(lens),
            "read_length_max": max(lens),
            "top_code_fraction": round(top, 5),
            "code_fractions": {k: round(v / len(codes), 6) for k, v in counts.items()},
            "flags": {str(k): v for k, v in sorted(dec.flags.items())},
        })
        print(f"{acc} {src['biosample_term_name']}: reads={len(lens)} codes={len(codes)} dot={counts.get('.', 0) / len(codes):.4f}")

    with (index_dir / "samples.jsonl").open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    prim = [r for r in rows if r["role"] == "primary"]
    vc = sorted(r["value_count"] for r in prim)
    aux = [r for r in rows if r["role"] == "auxiliary"]
    print(f"primary samples={len(prim)} values={sum(vc)} bytes={sum(r['sample_size_bytes'] for r in prim)} "
          f"median={vc[len(vc) // 2]} min={vc[0]} max={vc[-1]}")
    print(f"auxiliary samples={len(aux)} bytes={sum(r['sample_size_bytes'] for r in aux)}")


if __name__ == "__main__":
    main()
