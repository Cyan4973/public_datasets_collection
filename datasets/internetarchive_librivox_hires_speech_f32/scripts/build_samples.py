#!/usr/bin/env python3
"""Emit one raw little-endian float32 sample per pinned chapter recording.

The data-chunk payload of each Wave64 / RIFF-WAVE file is copied unchanged
(it is already little-endian IEEE-754 binary32, mono, 192 kHz). Header and
metadata chunks (fmt, bext, JUNK, cue, LIST, smpl, iXML, acid, list) are
dropped. Nothing is trimmed, resampled, rescaled or tiled.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import operator
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wavecodec  # noqa: E402

DATASET_ID = "internetarchive_librivox_hires_speech_f32"
SERIES_ID = "edwards_read_speech_pcm_f32_192k_mono"
CHUNK_BYTES = 8 * 1024 * 1024
MAX_ABS = 16.0
MIN_RMS = 1e-4
MAX_ZERO_FRACTION = 0.5
MIN_DISTINCT_HEAD = 10000
DISTINCT_HEAD_VALUES = 1_000_000
LATTICE_STRIDE = 101


def degeneracy_problems(stats: dict) -> list[str]:
    problems = []
    if stats["nonfinite"]:
        problems.append("NaN/Inf present")
    if stats["zero_count"] == stats["value_count"]:
        problems.append("all-zero")
    if stats["min"] == stats["max"]:
        problems.append("constant")
    if stats["zero_count"] / stats["value_count"] > MAX_ZERO_FRACTION:
        problems.append(f"zero fraction {stats['zero_count'] / stats['value_count']:.3f} > {MAX_ZERO_FRACTION}")
    if stats["rms"] < MIN_RMS:
        problems.append(f"rms {stats['rms']:.3g} < {MIN_RMS}")
    if max(abs(stats["min"]), abs(stats["max"])) > MAX_ABS:
        problems.append(f"peak beyond +-{MAX_ABS}")
    if stats["distinct_head"] < MIN_DISTINCT_HEAD:
        problems.append(f"only {stats['distinct_head']} distinct values in the first {DISTINCT_HEAD_VALUES}")
    return problems


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--audio-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("FATAL: build assumes a little-endian host for array('f') statistics")

    data_root = Path(args.data_root)
    audio_dir = Path(args.audio_dir)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    series_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.iterdir():
        stale.unlink()

    with open(args.pinned, newline="", encoding="utf-8") as fh:
        pins = list(csv.DictReader(fh, delimiter="\t"))

    rows = []
    for pin in pins:
        src = audio_dir / pin["file_name"]
        if not src.is_file() or src.stat().st_size != int(pin["size_bytes"]):
            raise SystemExit(f"FATAL: missing or wrong-size download {src}")
        info = wavecodec.parse(src)
        wavecodec.require_float32_mono_192k(info, pin["file_name"])
        if (info.container, info.data_offset, info.data_size) != (pin["container"], int(pin["data_offset"]), int(pin["data_bytes"])):
            raise SystemExit(f"FATAL: {pin['file_name']}: data chunk {info.data_offset}+{info.data_size} differs from pin")

        out = series_dir / f"{pin['sample_id']}.bin"
        tmp = out.with_suffix(".bin.tmp")
        sha = hashlib.sha256()
        n = zeros = 0
        total = sumsq = 0.0
        mn = math.inf
        mx = -math.inf
        head_values: set = set()
        lattice_hits = lattice_n = 0
        remaining = info.data_size
        with src.open("rb") as fin, tmp.open("wb") as fout:
            fin.seek(info.data_offset)
            while remaining:
                raw = fin.read(min(CHUNK_BYTES, remaining))
                if not raw or len(raw) % 4:
                    raise SystemExit(f"FATAL: short read in {src}")
                remaining -= len(raw)
                fout.write(raw)
                sha.update(raw)
                a = array.array("f")
                a.frombytes(raw)
                total += sum(a)
                sumsq += sum(map(operator.mul, a, a))
                mn = min(mn, min(a))
                mx = max(mx, max(a))
                zeros += a.count(0.0)
                if n < DISTINCT_HEAD_VALUES:
                    head_values.update(a[: DISTINCT_HEAD_VALUES - n])
                for x in a[(-n) % LATTICE_STRIDE :: LATTICE_STRIDE]:
                    lattice_n += 1
                    lattice_hits += (x * 8388608.0).is_integer()
                n += len(a)
        nonfinite = not math.isfinite(total) or not math.isfinite(sumsq)
        stats = {
            "value_count": n,
            "min": mn,
            "max": mx,
            "rms": math.sqrt(sumsq / n) if not nonfinite else float("nan"),
            "mean": total / n if not nonfinite else float("nan"),
            "zero_count": zeros,
            "nonfinite": nonfinite,
            "distinct_head": len(head_values),
            "lattice24_fraction_strided": lattice_hits / lattice_n,
        }
        problems = degeneracy_problems(stats)
        if problems:
            tmp.unlink()
            raise SystemExit(f"FATAL: {pin['sample_id']}: degenerate sample: {'; '.join(problems)}")
        tmp.rename(out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": pin["sample_id"],
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": info.data_size,
            "value_count": n,
            "sample_rate_hz": info.sample_rate,
            "channels": info.channels,
            "duration_s": round(n / info.sample_rate, 6),
            "source_item": pin["item"],
            "source_file": pin["file_name"],
            "source_md5": pin["md5"],
            "source_container": info.container,
            "source_data_offset": info.data_offset,
            "min": mn,
            "max": mx,
            "rms": round(stats["rms"], 9),
            "zero_count": zeros,
            "distinct_values_first_1m": stats["distinct_head"],
            "lattice24_fraction_strided": round(stats["lattice24_fraction_strided"], 6),
            "sha256": sha.hexdigest(),
        }
        rows.append(row)
        print(
            f"sample {pin['sample_id']} values={n} duration_s={row['duration_s']} min={mn:.6g} max={mx:.6g} "
            f"rms={stats['rms']:.6g} zeros={zeros} distinct_1m={stats['distinct_head']} "
            f"lattice24={stats['lattice24_fraction_strided']:.4f}",
            flush=True,
        )

    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_duration_s": round(sum(r["duration_s"] for r in rows), 3),
        "samples": [{k: r[k] for k in ("sample_id", "value_count", "sha256")} for r in rows],
    }
    stats_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"build_summary samples={summary['sample_count']} values={summary['total_values']} bytes={summary['total_size_bytes']} duration_s={summary['total_duration_s']}")


if __name__ == "__main__":
    main()
