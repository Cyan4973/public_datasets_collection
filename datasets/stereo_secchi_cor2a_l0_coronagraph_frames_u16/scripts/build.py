#!/usr/bin/env python3
"""Build little-endian uint16 COR2-A frames from the pinned STEREO-A SECCHI COR2 L0 d4 FITS files.

Local files only. One sample per FITS file: the complete 2048 x 2048 primary image in FITS
order (column fastest, then row), uint16 DN = stored big-endian int16 + BZERO (32768).
The ASCII TABLE extension (per-exposure metadata) is validated but not emitted.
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
import sccfits  # noqa: E402

DATASET_ID = "stereo_secchi_cor2a_l0_coronagraph_frames_u16"
SERIES_ID = "cor2a_total_brightness_dn_u16"
XOR_HIGH = bytes(b ^ 0x80 for b in range(256))
MIN_DISTINCT = 256
MAX_DOMINANT_FRACTION = 0.25
VALUE_FLOOR = 1900  # 2008+ bias regime: BIASMEAN ~2060, DATAMIN 2030-2052 on every probe
VALUE_CEIL = 16383  # 14-bit camera; onboard clip at 10485 above bias puts DATAMAX near 12560
MIN_YEARS = 15


def be_int16_bzero_to_le_uint16(raw: bytes) -> bytes:
    """Big-endian int16 + 32768 -> little-endian uint16 (byte swap and sign-bit XOR)."""
    if len(raw) % 2:
        raise ValueError("odd byte count")
    out = bytearray(len(raw))
    out[0::2] = raw[1::2]
    out[1::2] = raw[0::2].translate(XOR_HIGH)
    return bytes(out)


def value_stats(sample: bytes) -> dict:
    if sys.byteorder != "little":
        raise SystemExit("big-endian hosts are not supported")
    counts = collections.Counter(memoryview(sample).cast("H"))
    n = len(sample) // 2
    dominant_value, dominant_count = counts.most_common(1)[0]
    total = sum(v * c for v, c in counts.items())
    vmax = max(counts)
    return {
        "min": min(counts),
        "max": vmax,
        "distinct_values": len(counts),
        "dominant_value": dominant_value,
        "dominant_fraction": round(dominant_count / n, 6),
        "odd_count": sum(c for v, c in counts.items() if v & 1),
        "count_0": counts.get(0, 0),
        "count_at_max": counts[vmax],
        "mean": round(total / n, 3),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    pins = sccfits.read_tsv(args.recipe / "sources.tsv")
    plan_path = root / "downloads" / DATASET_ID / "download_plan.tsv"
    if not plan_path.exists():
        raise SystemExit(f"missing {plan_path}; run download.sh first")
    plan = {row["filename"]: row for row in sccfits.read_tsv(plan_path)}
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
        cards, comments, header_bytes = sccfits.parse_header(blob)
        if hashlib.sha256(blob[:header_bytes]).hexdigest() != pin["header_sha256"]:
            raise SystemExit(f"{name}: primary header sha256 differs from pin")
        facts = sccfits.check_layout(blob, len(blob), blob[header_bytes + sccfits.DATA_BYTES :])
        if facts["date_obs"] != pin["date_obs"]:
            raise SystemExit(f"{name}: DATE-OBS {facts['date_obs']} != pin {pin['date_obs']}")
        sample = be_int16_bzero_to_le_uint16(blob[header_bytes : header_bytes + sccfits.DATA_BYTES])
        del blob
        stats = value_stats(sample)
        problems = []
        if stats["count_0"]:
            problems.append(f"{stats['count_0']} zero (BLANK/missing) pixels")
        if stats["odd_count"]:
            problems.append(f"{stats['odd_count']} odd values on the DIV2CORR even lattice")
        if stats["min"] < VALUE_FLOOR or stats["max"] > VALUE_CEIL:
            problems.append(f"range {stats['min']}..{stats['max']} outside {VALUE_FLOOR}..{VALUE_CEIL}")
        if stats["distinct_values"] < MIN_DISTINCT:
            problems.append(f"only {stats['distinct_values']} distinct values")
        if stats["dominant_fraction"] > MAX_DOMINANT_FRACTION:
            problems.append(f"value {stats['dominant_value']} covers {stats['dominant_fraction']}")
        # Header DATAMIN/DATAMAX are recorded by secchi_reduce; agreement is reported, not required.
        header_minmax_match = (
            cards.get("DATAMIN") is not None and cards.get("DATAMAX") is not None
            and int(cards["DATAMIN"]) == stats["min"] and int(cards["DATAMAX"]) == stats["max"]
        )
        if not header_minmax_match:
            print(f"WARN {name}: stored min/max {stats['min']}/{stats['max']} != header "
                  f"DATAMIN/DATAMAX {cards.get('DATAMIN')}/{cards.get('DATAMAX')}")
        if problems:
            raise SystemExit(f"{name}: " + "; ".join(problems))
        sample_sha = hashlib.sha256(sample).hexdigest()
        if sample_sha in seen:
            raise SystemExit(f"{name}: duplicate image of {seen[sample_sha]}")
        seen[sample_sha] = name
        stem = name[: -len("_d4c2A.fts")]
        dest = out_dir / f"{stem}.u16"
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
            "shape": [sccfits.NAXIS, sccfits.NAXIS],
            "axes": ["ccd_row", "ccd_column"],
            "source_file": name,
            "date_obs": facts["date_obs"],
            "day": pin["day"],
            "exptime_s": facts["exptime"],
            "biasmean": facts["biasmean"],
            "idecomp_status1_warning": facts["idecomp_status1_warning"],
            "header_datamin": cards.get("DATAMIN"),
            "header_datamax": cards.get("DATAMAX"),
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
            f"{name} {facts['date_obs']} min={stats['min']} max={stats['max']} distinct={stats['distinct_values']} "
            f"dominant={stats['dominant_value']}@{stats['dominant_fraction']} at_max={stats['count_at_max']} "
            f"mean={stats['mean']} status1={facts['idecomp_status1_warning']}"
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
        "idecomp_status1_warning_frames": sum(1 for r in rows if r["idecomp_status1_warning"]),
        "header_minmax_match_frames": sum(1 for r in rows if r["header_minmax_match"]),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "max_dominant_fraction": max(r["dominant_fraction"] for r in rows),
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
