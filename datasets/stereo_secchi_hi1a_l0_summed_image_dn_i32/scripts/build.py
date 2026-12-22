#!/usr/bin/env python3
"""Build little-endian int32 HI-1A frames from the pinned STEREO-A SECCHI HI-1 L0 s4h1A FITS files.

Local files only. One sample per FITS file: the complete 1024 x 1024 primary image in FITS
order (column fastest, then row), int32 DN = stored big-endian int32 (BZERO 0, BSCALE 1),
byte-swapped to little-endian. The ASCII TABLE extension (per-exposure metadata) is validated
but not emitted.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hi1fits  # noqa: E402

DATASET_ID = "stereo_secchi_hi1a_l0_summed_image_dn_i32"
SERIES_ID = "hi1a_summed_image_dn_i32"
MIN_DISTINCT = 4096
MAX_DOMINANT_FRACTION = 0.10  # zeros (<= 5%) included in the count
VALUE_FLOOR = 0  # 0 = FITS BLANK (dropped telemetry block), kept; negatives are fatal
MAX_ZERO_PIXELS = hi1fits.MAX_ZERO_PIXELS  # more than 5% zero pixels = mostly-dropout frame, fatal
VALUE_CEIL = 30 * 4 * 16383  # 30 exposures x 2x2 binned 14-bit pixels = 1,965,960
MIN_YEARS = 17


def be_int32_to_le_int32(raw: bytes) -> bytes:
    """Big-endian int32 -> little-endian int32 (pure byte swap; BZERO 0, BSCALE 1)."""
    if len(raw) % 4:
        raise ValueError("byte count not a multiple of 4")
    out = bytearray(len(raw))
    out[0::4] = raw[3::4]
    out[1::4] = raw[2::4]
    out[2::4] = raw[1::4]
    out[3::4] = raw[0::4]
    return bytes(out)


def value_stats(sample: bytes) -> dict:
    if sys.byteorder != "little":
        raise SystemExit("big-endian hosts are not supported")
    values = array.array("i")
    values.frombytes(sample)
    counts = collections.Counter(values)
    n = len(values)
    dominant_value, dominant_count = counts.most_common(1)[0]
    vmin, vmax = min(counts), max(counts)
    return {
        "min": vmin,
        "max": vmax,
        "distinct_values": len(counts),
        "dominant_value": dominant_value,
        "dominant_fraction": round(dominant_count / n, 6),
        "count_0": counts.get(0, 0),
        "zero_fraction": round(counts.get(0, 0) / n, 6),
        "count_negative": sum(c for v, c in counts.items() if v < 0),
        "min_nonzero": min((v for v in counts if v != 0), default=0),
        "count_at_min": counts[vmin],
        "count_at_max": counts[vmax],
        "frac_ge_65536": round(sum(c for v, c in counts.items() if v >= 65536) / n, 6),
        "mean": round(sum(values) / n, 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    pins = hi1fits.read_tsv(args.recipe / "sources.tsv")
    plan_path = root / "downloads" / DATASET_ID / "download_plan.tsv"
    if not plan_path.exists():
        raise SystemExit(f"missing {plan_path}; run download.sh first")
    plan = {row["filename"]: row for row in hi1fits.read_tsv(plan_path)}
    if set(plan) != {p["filename"] for p in pins}:
        raise SystemExit("download_plan.tsv does not cover exactly the pinned files; rerun download.sh")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for d in (out_dir, index_path.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()

    rows = []
    seen: dict[str, str] = {}
    for pin in pins:
        name = pin["filename"]
        src = root / "downloads" / DATASET_ID / "fits" / name
        blob = src.read_bytes()
        if len(blob) != int(pin["size_bytes"]):
            raise SystemExit(f"{name}: size {len(blob)} != pinned {pin['size_bytes']}")
        sha = hashlib.sha256(blob).hexdigest()
        if sha != plan[name]["sha256"]:
            raise SystemExit(f"{name}: sha256 {sha} != download plan {plan[name]['sha256']}")
        cards, _, header_bytes = hi1fits.parse_header(blob)
        if hashlib.sha256(blob[:header_bytes]).hexdigest() != pin["header_sha256"]:
            raise SystemExit(f"{name}: primary header sha256 differs from pin")
        facts = hi1fits.check_layout(blob, len(blob), blob[header_bytes + hi1fits.DATA_BYTES :])
        if facts["date_obs"] != pin["date_obs"]:
            raise SystemExit(f"{name}: DATE-OBS {facts['date_obs']} != pin {pin['date_obs']}")
        sample = be_int32_to_le_int32(blob[header_bytes : header_bytes + hi1fits.DATA_BYTES])
        del blob
        stats = value_stats(sample)
        problems = []
        if stats["count_0"] > MAX_ZERO_PIXELS:
            problems.append(f"{stats['count_0']} zero (BLANK/dropout) pixels > {MAX_ZERO_PIXELS}")
        if stats["count_0"] != facts["datazer"]:
            # DATAZER is secchi_reduce's own zero count; disagreement means a corrupt payload
            problems.append(f"{stats['count_0']} zero pixels != header DATAZER {facts['datazer']}")
        if stats["min"] < VALUE_FLOOR or stats["max"] > VALUE_CEIL:
            problems.append(f"range {stats['min']}..{stats['max']} outside {VALUE_FLOOR}..{VALUE_CEIL}")
        if stats["distinct_values"] < MIN_DISTINCT:
            problems.append(f"only {stats['distinct_values']} distinct values")
        if stats["dominant_fraction"] > MAX_DOMINANT_FRACTION:
            problems.append(f"value {stats['dominant_value']} covers {stats['dominant_fraction']}")
        # Header DATAMIN/DATAMAX are written by secchi_reduce with ~6 significant digits;
        # agreement within 1e-5 relative is reported, not required.
        hmin, hmax = cards.get("DATAMIN"), cards.get("DATAMAX")
        header_minmax_match = (
            isinstance(hmin, (int, float)) and isinstance(hmax, (int, float))
            and abs(hmin - stats["min"]) <= max(1.0, 1e-5 * abs(hmin))
            and abs(hmax - stats["max"]) <= max(1.0, 1e-5 * abs(hmax))
        )
        if not header_minmax_match:
            print(f"WARN {name}: stored min/max {stats['min']}/{stats['max']} != header DATAMIN/DATAMAX {hmin}/{hmax}")
        if problems:
            raise SystemExit(f"{name}: " + "; ".join(problems))
        sample_sha = hashlib.sha256(sample).hexdigest()
        if sample_sha in seen:
            raise SystemExit(f"{name}: duplicate image of {seen[sample_sha]}")
        seen[sample_sha] = name
        stem = name[: -len("_s4h1A.fts")]
        dest = out_dir / f"{stem}.i32"
        tmp = dest.with_suffix(".i32.tmp")
        tmp.write_bytes(sample)
        os.replace(tmp, dest)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(dest.relative_to(root)),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 4,
            "shape": [hi1fits.NAXIS, hi1fits.NAXIS],
            "axes": ["ccd_row", "ccd_column"],
            "source_file": name,
            "date_obs": facts["date_obs"],
            "day": pin["day"],
            "exptime_s": facts["exptime"],
            "biasmean": facts["biasmean"],
            "header_cosmics": facts["cosmics"],
            "header_datasat": facts["datasat"],
            "header_dsatval": facts["dsatval"],
            "header_nmissing": facts["nmissing"],
            "header_datazer": facts["datazer"],
            "header_datamin": hmin,
            "header_datamax": hmax,
            "header_minmax_match": header_minmax_match,
            "source_url": pin["url"],
            "source_size_bytes": int(pin["size_bytes"]),
            "source_sha256": sha,
            "header_sha256": pin["header_sha256"],
            "sample_sha256": sample_sha,
            **stats,
        }
        rows.append(row)
        print(
            f"{name} {facts['date_obs']} zeros={stats['count_0']} nmissing={facts['nmissing']} "
            f"min={stats['min']}x{stats['count_at_min']} max={stats['max']} "
            f"distinct={stats['distinct_values']} dominant={stats['dominant_value']}@{stats['dominant_fraction']} "
            f"ge65536={stats['frac_ge_65536']} mean={stats['mean']}"
        )

    years = sorted({r["day"][:4] for r in rows})
    if len(years) < MIN_YEARS:
        raise SystemExit(f"only {len(years)} distinct years covered: {years}")
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp_index, index_path)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "source_bytes": sum(r["source_size_bytes"] for r in rows),
        "years": {y: sum(1 for r in rows if r["day"].startswith(y)) for y in years},
        "header_minmax_match_frames": sum(1 for r in rows if r["header_minmax_match"]),
        "frames_with_zero_pixels": sum(1 for r in rows if r["count_0"]),
        "total_zero_pixels": sum(r["count_0"] for r in rows),
        "max_zero_fraction": max(r["zero_fraction"] for r in rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "max_dominant_fraction": max(r["dominant_fraction"] for r in rows),
        "min_distinct_values": min(r["distinct_values"] for r in rows),
        "mean_frac_ge_65536": round(sum(r["frac_ge_65536"] for r in rows) / len(rows), 6),
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
