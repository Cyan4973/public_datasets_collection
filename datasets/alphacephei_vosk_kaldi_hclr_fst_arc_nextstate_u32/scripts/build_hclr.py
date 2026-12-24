#!/usr/bin/env python3
"""Build: one uint32 little-endian nextstate sample per Vosk model HCLr.fst."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hclr_fst import iter_hclr  # noqa: E402

DATASET_ID = "alphacephei_vosk_kaldi_hclr_fst_arc_nextstate_u32"
SERIES_ID = "hclr_arc_nextstate_u32"


def load_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()

    root = a.data_root
    dl = root / "downloads" / DATASET_ID / "members"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, idx_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u32"):
        old.unlink()

    rows = []
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "models": []}
    for src in load_sources(a.sources):
        model = src["model"]
        member = dl / f"{model}.HCLr.fst.deflate"
        ok = Path(str(member) + ".ok")
        if not member.is_file() or not ok.is_file():
            raise SystemExit(f"missing validated download for {model}: {member}")
        info: dict = {}
        out = out_dir / f"{model}.u32"
        tmp = out.with_suffix(".u32.tmp")
        n = 0
        with open(tmp, "wb") as fo:
            for chunk in iter_hclr(member, int(src["hclr_crc32"]), int(src["hclr_usize"]), info):
                fo.write(chunk.tobytes())  # host is little-endian (asserted in hclr_fst)
                n += len(chunk)
        os.replace(tmp, out)
        if n != info["numarcs"]:
            raise SystemExit(f"{model}: wrote {n} values, header says {info['numarcs']}")
        if (info["numstates"], info["numarcs"]) != (int(src["fst_numstates"]), int(src["fst_numarcs"])):
            raise SystemExit(f"{model}: header counts differ from pinned sources.tsv values")
        size = out.stat().st_size
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": size,
            "value_count": n,
            "model": model,
            "license_cell": src["license_cell"],
            "source_url": src["zip_url"],
            "source_member": src["hclr_member"],
            "source_member_crc32": int(src["hclr_crc32"]),
            "fst_numstates": info["numstates"],
            "fst_numarcs": info["numarcs"],
            "min": info["nextstate_min"],
            "max": info["nextstate_max"],
            "values_above_u16": info["nextstate_above_u16"],
            "sha256": info["sha256"],
        }
        rows.append(row)
        stats["models"].append({"model": model, **{k: v for k, v in info.items()}})
        print(
            f"{model}: states={info['numstates']} arcs={n} max={info['nextstate_max']} "
            f"above_u16={info['nextstate_above_u16'] / n:.3f} bytes={size}",
            flush=True,
        )
    with open(idx_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats["sample_count"] = len(rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={stats['sample_count']} total_bytes={stats['total_size_bytes']} total_values={stats['total_values']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
