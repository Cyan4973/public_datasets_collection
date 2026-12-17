#!/usr/bin/env python3
"""Build little-endian uint16 samples from the pinned raw HARPS HAM tungsten flat frames.

Local files only. One sample per raw file: the two CCD image extensions (chip index 1,
then chip index 2) in file order, each 4096 rows x 2148 columns in FITS order (column
fastest), prescan/overscan columns kept; uint16 ADU = stored big-endian int16 + BZERO
(32768). The .Z stream is decoded by the pure-stdlib LZW decoder (scripts/unlzw.py) and
must reproduce the decompressed-FITS SHA-256 that download.sh recorded via gzip -dc.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harps_fits  # noqa: E402
import unlzw  # noqa: E402

DATASET_ID = "eso_harps_ham_tungsten_flat_raw_frames_u16"
SERIES_ID = "harps_tungsten_flat_adu_u16"
XOR_HIGH = bytes(b ^ 0x80 for b in range(256))
PRESCAN = 50
OVERSCAN = 50

# Degeneracy / regime thresholds shared with verify.py (keep in sync).
MIN_DISTINCT = 2000
MAX_DOMINANT_FRACTION = 0.08
BIAS_MEDIAN_RANGE = (100, 600)   # prescan/overscan median per chip (observed ~175-255 ADU)
CHIP_MEDIAN_RANGE = (100, 2000)  # inter-order floor dominates the image median
MIN_CHIP_P99 = 1500              # lamp-illuminated orders must be present on both chips
MAX_SATURATED_FRACTION = 0.001   # pixels at 65535


def read_tsv(path: Path) -> list[dict]:
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:]]


def be_int16_bzero_to_le_uint16(raw: bytes) -> bytes:
    """Big-endian int16 + 32768 -> little-endian uint16 (byte swap and sign-bit XOR)."""
    if len(raw) % 2:
        raise ValueError("odd byte count")
    out = bytearray(len(raw))
    out[0::2] = raw[1::2]
    out[1::2] = raw[0::2].translate(XOR_HIGH)
    return bytes(out)


def quantile(counts: dict[int, int], n: int, q: float) -> int:
    target = int(q * (n - 1))
    acc = 0
    for value in sorted(counts):
        acc += counts[value]
        if acc > target:
            return value
    raise AssertionError("empty histogram")


def chip_stats(chip_le: bytes) -> dict:
    view = memoryview(chip_le).cast("H")
    counts = collections.Counter(view)
    n = len(view)
    width = harps_fits.NAXIS1
    border = collections.Counter()
    for r in range(0, harps_fits.NAXIS2, 16):
        row = view[r * width : (r + 1) * width]
        border.update(row[:PRESCAN])
        border.update(row[width - OVERSCAN :])
    dom_value, dom_count = counts.most_common(1)[0]
    return {
        "min": min(counts),
        "max": max(counts),
        "median": quantile(counts, n, 0.5),
        "p90": quantile(counts, n, 0.9),
        "p99": quantile(counts, n, 0.99),
        "mean": round(sum(v * c for v, c in counts.items()) / n, 3),
        "distinct_values": len(counts),
        "dominant_value": dom_value,
        "dominant_fraction": round(dom_count / n, 6),
        "saturated_count": counts.get(65535, 0),
        "border_median": quantile(border, sum(border.values()), 0.5),
    }


def check_chip(name: str, index: int, s: dict) -> list[str]:
    problems = []
    if not BIAS_MEDIAN_RANGE[0] <= s["border_median"] <= BIAS_MEDIAN_RANGE[1]:
        problems.append(f"chip{index} prescan/overscan median {s['border_median']} outside {BIAS_MEDIAN_RANGE}")
    if not CHIP_MEDIAN_RANGE[0] <= s["median"] <= CHIP_MEDIAN_RANGE[1]:
        problems.append(f"chip{index} median {s['median']} outside {CHIP_MEDIAN_RANGE}")
    if s["p99"] < MIN_CHIP_P99:
        problems.append(f"chip{index} p99 {s['p99']} < {MIN_CHIP_P99} (lamp not illuminating?)")
    if s["distinct_values"] < MIN_DISTINCT:
        problems.append(f"chip{index} only {s['distinct_values']} distinct values")
    if s["dominant_fraction"] > MAX_DOMINANT_FRACTION:
        problems.append(f"chip{index} value {s['dominant_value']} covers {s['dominant_fraction']}")
    if s["saturated_count"] > MAX_SATURATED_FRACTION * harps_fits.NAXIS1 * harps_fits.NAXIS2:
        problems.append(f"chip{index} {s['saturated_count']} saturated pixels")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    pins = read_tsv(args.recipe / "sources.tsv")
    plan_path = root / "downloads" / DATASET_ID / "download_plan.tsv"
    if not plan_path.exists():
        raise SystemExit(f"missing {plan_path}; run download.sh first")
    plan = {row["dp_id"]: row for row in read_tsv(plan_path)}
    if set(plan) != {p["dp_id"] for p in pins}:
        raise SystemExit("download_plan.tsv does not cover exactly the pinned frames; rerun download.sh")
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
        dp = pin["dp_id"]
        src = root / "downloads" / DATASET_ID / "raw" / f"{dp}.fits.Z"
        zblob = src.read_bytes()
        if len(zblob) != int(pin["size_bytes"]):
            raise SystemExit(f"{dp}: size {len(zblob)} != pinned {pin['size_bytes']}")
        zsha = hashlib.sha256(zblob).hexdigest()
        if zsha != plan[dp]["sha256"]:
            raise SystemExit(f"{dp}: sha256 {zsha} != download plan {plan[dp]['sha256']}")
        if hashlib.sha256(zblob[: int(pin["prefix_bytes"])]).hexdigest() != pin["prefix_sha256"]:
            raise SystemExit(f"{dp}: compressed prefix differs from pin")
        fits = unlzw.decompress(zblob)
        del zblob
        fsha = hashlib.sha256(fits).hexdigest()
        if len(fits) != int(plan[dp]["fits_bytes"]) or fsha != plan[dp]["fits_sha256"]:
            raise SystemExit(f"{dp}: LZW decode differs from the gzip -dc decode recorded at download")
        facts = harps_fits.layout(fits)
        if facts["primary_header_sha256"] != pin["primary_header_sha256"]:
            raise SystemExit(f"{dp}: primary header differs from pin")
        if facts["date_obs"] != pin["date_obs"]:
            raise SystemExit(f"{dp}: DATE-OBS {facts['date_obs']} != pin {pin['date_obs']}")
        parts = []
        chips = []
        problems = []
        for index, chip in enumerate(facts["chips"], start=1):
            off = chip["data_offset"]
            le = be_int16_bzero_to_le_uint16(fits[off : off + harps_fits.CHIP_BYTES])
            s = chip_stats(le)
            problems += check_chip(dp, index, s)
            chips.append({"chip_index": index, "gain_e_per_adu_header": chip["gain"], "ron_e": chip["ron"], **s})
            parts.append(le)
        del fits
        if problems:
            raise SystemExit(f"{dp}: " + "; ".join(problems))
        sample = b"".join(parts)
        sample_sha = hashlib.sha256(sample).hexdigest()
        if sample_sha in seen:
            raise SystemExit(f"{dp}: duplicate image of {seen[sample_sha]}")
        seen[sample_sha] = dp
        dest = out_dir / f"{dp.replace(':', '-')}.u16"
        tmp = dest.with_suffix(".u16.tmp")
        tmp.write_bytes(sample)
        os.replace(tmp, dest)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(dest.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 2,
            "shape": [2, harps_fits.NAXIS2, harps_fits.NAXIS1],
            "axes": ["chip", "ccd_row", "ccd_column"],
            "dp_id": dp,
            "target_day": pin["target_day"],
            "date_obs": facts["date_obs"],
            "exptime_s": facts["exptime"],
            "prog_id": facts["prog_id"],
            "min": min(c["min"] for c in chips),
            "max": max(c["max"] for c in chips),
            "chips": chips,
            "source_url": pin["url"],
            "source_size_bytes": int(pin["size_bytes"]),
            "source_sha256": zsha,
            "fits_sha256": fsha,
            "sample_sha256": sample_sha,
        }
        rows.append(row)
        print(f"{dp} exptime={facts['exptime']} " + " ".join(
            f"chip{c['chip_index']}:bias={c['border_median']},median={c['median']},p90={c['p90']},p99={c['p99']},"
            f"max={c['max']},distinct={c['distinct_values']}" for c in chips))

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
        "years": dict(collections.Counter(r["target_day"][:4] for r in rows)),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "per_chip_median_range": {
            f"chip{i}": [min(r["chips"][i - 1]["median"] for r in rows), max(r["chips"][i - 1]["median"] for r in rows)]
            for i in (1, 2)
        },
        "per_chip_p99_range": {
            f"chip{i}": [min(r["chips"][i - 1]["p99"] for r in rows), max(r["chips"][i - 1]["p99"] for r in rows)]
            for i in (1, 2)
        },
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
