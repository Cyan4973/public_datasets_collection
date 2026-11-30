#!/usr/bin/env python3
"""Local build: decode pinned Juno SPK type-1 segments into little-endian float64 samples.

One sample per kept segment (type 1, target -61, center 5, frame 1):
  primary   juno_spk_type1_mda_record_f64/<stem>_s<ordinal>.bin   N x 71 MDA words
  auxiliary juno_spk_type1_record_epoch_f64/<stem>_s<ordinal>.bin  N record epochs
The epoch directory and the trailing N word are validated and not emitted.
Byte-identical MDA blocks (none expected) would be emitted once and logged.
"""
from __future__ import annotations

import argparse
from array import array
import hashlib
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_type1 as spk  # noqa: E402
from download_check import check_file, load  # noqa: E402

DATASET_ID = "naif_juno_rec_orbit_spk_mda_records_f64"
MDA = "juno_spk_type1_mda_record_f64"
EPOCH = "juno_spk_type1_record_epoch_f64"


def le_doubles(raw: bytes) -> array:
    a = array("d", raw)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    recipe, data = Path(args.recipe), Path(args.data_dir).resolve()
    sources = load(str(recipe / "sources.tsv"))
    segments = load(str(recipe / "segments.tsv"))
    downloads = data / "downloads" / DATASET_ID / "spk"
    samples = data / "samples" / DATASET_ID
    index_dir = data / "index" / DATASET_ID
    filtered = data / "filtered" / DATASET_ID
    if samples.exists():
        shutil.rmtree(samples)
    for d in (samples / MDA, samples / EPOCH, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)

    rows, seg_stats, duplicates = [], [], []
    seen: dict[str, str] = {}
    for src in sources:
        name = src["file_name"]
        path = downloads / name
        if not path.is_file():
            raise SystemExit(f"missing download {path}; run download.sh first")
        _digest, kept, fr = check_file(src, segments, path)
        blob = path.read_bytes()
        stem = name[: -len(".bsp")]
        for s in kept:
            label = f"{name}#{s['ordinal']}"
            raw = blob[(s["begin"] - 1) * 8 : s["end"] * 8]
            res = spk.split_type1(raw, fr["endian"], s["et_begin"], s["et_end"], label)
            n = res["n"]
            mda_le = res["mda_le"]
            sha = hashlib.sha256(mda_le).hexdigest()
            if sha in seen:
                duplicates.append({"segment": label, "duplicate_of": seen[sha]})
                print(f"duplicate MDA block {label} == {seen[sha]}; not emitted")
                continue
            seen[sha] = label
            words = array("d", raw)
            if fr["endian"] == ">" and sys.byteorder == "little":
                words.byteswap()
            epochs = words[71 * n : 72 * n]
            if sys.byteorder == "big":
                epochs.byteswap()
            epoch_le = epochs.tobytes()
            base = f"{stem}_s{s['ordinal']:02d}.bin"
            common = {
                "source_file": name,
                "segment_ordinal": s["ordinal"],
                "et_begin": s["et_begin"],
                "et_end": s["et_end"],
                "n_records": n,
            }
            for series, payload, shape, role in ((MDA, mda_le, [n, 71], "primary"), (EPOCH, epoch_le, [n], "auxiliary")):
                rel = f"samples/{DATASET_ID}/{series}/{base}"
                (data / rel).write_bytes(payload)
                vals = le_doubles(payload)
                rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": series,
                    "sample_path": rel,
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(vals),
                    "role": role,
                    "shape": shape,
                    "min": min(vals),
                    "max": max(vals),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    **common,
                })
            seg_stats.append({
                "segment": label,
                **common,
                "tl_equals_epoch": res["tl_equals_epoch"],
                "g_padding_consistent": res["g_padding_consistent"],
                "dt_tail_zero_consistent": res["dt_tail_zero_consistent"],
                "max_kqmax1": res["max_kqmax1"],
            })
            print(f"{label}: N={n} values={71 * n}")

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    prim = [r for r in rows if r["role"] == "primary"]
    aux = [r for r in rows if r["role"] == "auxiliary"]
    total_records = sum(s["n_records"] for s in seg_stats)
    stats = {
        "dataset_id": DATASET_ID,
        "files": len(sources),
        "segments": len(seg_stats),
        "records": total_records,
        "duplicates": duplicates,
        "primary_sample_count": len(prim),
        "primary_value_count": sum(r["value_count"] for r in prim),
        "primary_sample_bytes": sum(r["sample_size_bytes"] for r in prim),
        "auxiliary_sample_bytes": sum(r["sample_size_bytes"] for r in aux),
        "tl_equals_epoch_records": sum(s["tl_equals_epoch"] for s in seg_stats),
        "g_padding_consistent_records": sum(s["g_padding_consistent"] for s in seg_stats),
        "dt_tail_zero_consistent_records": sum(s["dt_tail_zero_consistent"] for s in seg_stats),
        "per_segment": seg_stats,
    }
    (filtered / "segment_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_segment"}))


if __name__ == "__main__":
    main()
