#!/usr/bin/env python3
"""Build little-endian float64 BITalino skin-conductance samples, one per subject.

Input: the pinned VPxx/BitalinoGSR.txt files listed in download_inventory.json.
Each row is '<value uS>\\t<hhmmss.fff>\\tRaw' + CRLF. Only column 1 (value) is
emitted, every row in file order, parsed with float() (correctly rounded) and
packed with struct '<d'. No snapping, offset removal, filtering or resampling.

Keep rule (verify.py re-implements it independently): a subject file is
excluded whole, and listed in ingest_stats.json, if
  - any row is malformed (not exactly 3 tab-separated fields, label != 'Raw',
    value token not a plain finite decimal, line not CRLF-terminated), or
  - any value lies outside the sanity range [-20, 60] uS, or
  - fewer than 99.9 % of rows sit on the BITalino EDA lattice
    v = B + k * STEP (|k - round(k)| <= 1e-6, 0 <= round(k) <= 1023), or
  - more than 1 % of values are float32-exact (VP80-like transfer function), or
  - it has fewer than 1,000 rows or is bit-constant.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "physionet_ecg_spider_clip_bitalino_skin_conductance_lattice_f64"
SERIES_ID = "bitalino_eda_skin_conductance_us_f64"
STEP = 50.0 / (0.94 * 1024.0)  # 0.05194481382978723 uS per ADC code (fitted, see README)
BASE = -12.5689449347195  # printed value of ADC code 0
LATTICE_TOL = 1e-6
CODE_MAX = 1023
LATTICE_MIN_FRACTION = 0.999
F32_MAX_FRACTION = 0.01
RANGE_LO, RANGE_HI = -20.0, 60.0
MIN_ROWS = 1000
VALUE_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][-+]?[0-9]+)?\Z")
TS_RE = re.compile(r"[0-9]{6}(?:\.[0-9]+)?\Z")


def f32_exact(v: float) -> bool:
    try:
        return struct.unpack("<f", struct.pack("<f", v))[0] == v
    except OverflowError:
        return False


def parse_file(path: Path) -> tuple[list[float] | None, dict]:
    text = path.read_bytes().decode("ascii")
    info: dict = {}
    if not text.endswith("\n"):
        return None, {"reason": "malformed_row", "detail": "file does not end with a newline"}
    lines = text.split("\n")[:-1]
    values: list[float] = []
    ts_bad = 0
    ts_decreases = 0
    prev_ts = None
    for number, line in enumerate(lines, 1):
        if not line.endswith("\r"):
            return None, {"reason": "malformed_row", "detail": f"line {number} not CRLF-terminated"}
        fields = line[:-1].split("\t")
        if len(fields) != 3 or fields[2] != "Raw" or not VALUE_RE.match(fields[0]):
            return None, {"reason": "malformed_row", "detail": f"line {number}: {line[:60]!r}"}
        v = float(fields[0])
        if not math.isfinite(v):
            return None, {"reason": "malformed_row", "detail": f"line {number}: non-finite value"}
        values.append(v)
        ts = fields[1]
        if not TS_RE.match(ts):
            ts_bad += 1
        else:
            t = float(ts)
            if prev_ts is not None and t < prev_ts:
                ts_decreases += 1
            prev_ts = t
    info["rows"] = len(values)
    info["timestamp_nonconforming_rows"] = ts_bad
    info["timestamp_decreases"] = ts_decreases
    info["first_timestamp"] = lines[0].split("\t")[1] if lines else None
    info["last_timestamp"] = lines[-1].split("\t")[1] if lines else None
    return values, info


def describe(values: list[float]) -> dict:
    n = len(values)
    on_lattice = 0
    codes_min, codes_max = None, None
    for v in values:
        k = (v - BASE) / STEP
        r = round(k)
        if abs(k - r) <= LATTICE_TOL and 0 <= r <= CODE_MAX:
            on_lattice += 1
            codes_min = r if codes_min is None or r < codes_min else codes_min
            codes_max = r if codes_max is None or r > codes_max else codes_max
    f32 = sum(1 for v in values if f32_exact(v))
    packed = [struct.pack("<d", v) for v in values]
    holds = sum(1 for i in range(1, n) if packed[i] == packed[i - 1])
    return {
        "lattice_rows": on_lattice,
        "lattice_fraction": on_lattice / n if n else 0.0,
        "off_lattice_rows": n - on_lattice,
        "code_min": codes_min,
        "code_max": codes_max,
        "float32_exact_rows": f32,
        "float32_exact_fraction": f32 / n if n else 0.0,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "negative_rows": sum(1 for v in values if v < 0),
        "zero_rows": sum(1 for v in values if v == 0),
        "distinct_values": len(set(packed)),
        "hold_fraction": holds / (n - 1) if n > 1 else 0.0,
        "out_of_range_rows": sum(1 for v in values if not (RANGE_LO <= v <= RANGE_HI)),
    }


def keep_decision(n: int, d: dict) -> tuple[bool, str]:
    if n < MIN_ROWS:
        return False, "too_few_rows"
    if d["out_of_range_rows"]:
        return False, "out_of_sanity_range"
    if d["lattice_fraction"] < LATTICE_MIN_FRACTION:
        return False, "off_bitalino_eda_lattice"
    if d["float32_exact_fraction"] > F32_MAX_FRACTION:
        return False, "float32_exact_transfer"
    if d["distinct_values"] < 2:
        return False, "bit_constant"
    return True, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--min-kept", type=int, default=50, help="fatal floor on kept subjects (lowered only by the synthetic self-test)")
    args = ap.parse_args()

    inventory = json.loads((args.download_dir / "download_inventory.json").read_text(encoding="utf-8"))
    out_dir = args.samples_root / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict] = []
    per_file: list[dict] = []
    excluded: list[dict] = []
    for entry in inventory["files"]:
        subject = entry["subject"]
        path = args.download_dir / entry["path"]
        values, info = parse_file(path)
        record = {"subject": subject, "source_path": entry["path"], "source_sha256": entry["sha256"], **info}
        if values is None:
            excluded.append({"subject": subject, "reason": info["reason"], "detail": info["detail"]})
            per_file.append(record)
            print(f"{subject}: EXCLUDED {info['reason']} ({info['detail']})")
            continue
        d = describe(values)
        record.update(d)
        keep, reason = keep_decision(len(values), d)
        record["kept"] = keep
        per_file.append(record)
        if not keep:
            excluded.append({"subject": subject, "reason": reason,
                             "detail": f"lattice_fraction={d['lattice_fraction']:.6f} float32_exact_fraction={d['float32_exact_fraction']:.6f} range=[{d['min']},{d['max']}]"})
            print(f"{subject}: EXCLUDED {reason} lattice={d['lattice_fraction']:.6f} f32={d['float32_exact_fraction']:.6f}")
            continue
        payload = struct.pack(f"<{len(values)}d", *values)
        sample_path = out_dir / f"{subject}.bin"
        sample_path.write_bytes(payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample_path.relative_to(args.data_root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "subject": subject,
            "source_path": entry["path"],
            "source_sha256": entry["sha256"],
            "min": d["min"],
            "max": d["max"],
            "negative_count": d["negative_rows"],
            "zero_count": d["zero_rows"],
            "distinct_values": d["distinct_values"],
            "hold_fraction": round(d["hold_fraction"], 6),
            "lattice_fraction": round(d["lattice_fraction"], 6),
            "code_min": d["code_min"],
            "code_max": d["code_max"],
            "float32_exact_fraction": round(d["float32_exact_fraction"], 6),
        })
        print(f"{subject}: kept n={len(values)} range=[{d['min']:.4f},{d['max']:.4f}] codes={d['code_min']}..{d['code_max']} "
              f"lattice={d['lattice_fraction']:.6f} f32={d['float32_exact_fraction']:.4f} neg={d['negative_rows']} "
              f"distinct={d['distinct_values']} hold={d['hold_fraction']:.3f}")

    if len(rows) < args.min_kept:
        print(f"only {len(rows)} subjects kept; expected about 56", file=sys.stderr)
        return 1
    with args.index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {
        "subjects_listed": len(inventory["files"]),
        "subjects_kept": len(rows),
        "subjects_excluded": len(excluded),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "negative_values": sum(r["negative_count"] for r in rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "off_lattice_rows_in_kept": sum(f.get("off_lattice_rows", 0) for f in per_file if f.get("kept")),
    }
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "step": STEP, "base": BASE,
             "keep_rule": {"lattice_tol_codes": LATTICE_TOL, "code_max": CODE_MAX, "lattice_min_fraction": LATTICE_MIN_FRACTION,
                           "float32_max_fraction": F32_MAX_FRACTION, "range": [RANGE_LO, RANGE_HI], "min_rows": MIN_ROWS},
             "totals": totals, "excluded": excluded, "files": per_file}
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"kept {len(rows)} subjects, excluded {len(excluded)}: {totals}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
