#!/usr/bin/env python3
"""Viking Lander 2 seismometer high-rate X-axis CSV (VL2-M-SEIS-5-RDR-V1.0).

Subcommands:
  validate  download-time semantic checks of the label, format document and rows
  build     emit one int8 sample per contiguous high-rate session + samples.jsonl

Row policy (shared by validate and build; scripts/verify.py re-implements it):
  * a row must have exactly 89 comma-separated fields: ARCHIVED_RECORD_NUMBER,
    SEISMIC_SOL, sol, hour, minute, second, then 83 X-axis readings;
    otherwise it is dropped as malformed_fieldcount
  * every field must parse (integers; SEISMIC_SOL as a decimal), sol >= 0,
    hour 0..24, minute 0..59, second 0..60 (the restoration
    writes rounded second = 60 on a few rows); otherwise malformed_parse
  * every reading must lie in -128..127 (int8), otherwise out_of_range
  * ARCHIVED_RECORD_NUMBER must strictly increase through the file (fatal)
  * a row whose readings are all zero is a telemetry dropout: dropped
  * a row whose (time fields 2-6, 83 readings) equal an earlier kept row is a
    restoration duplicate: dropped
  * malformed + out-of-range rows above 0.5% of rows is fatal
Session policy (archive order, never re-sorted):
  * row time t = sol * 88775.24 + hour*3600 + minute*60 + second (seconds;
    one Mars sol of lander local time is 88775.24 s, so a session that runs
    through local midnight (hour 24 -> next sol hour 0) stays continuous)
  * a kept row continues the current session when the previous row in archive
    order was kept and 3.0 <= t - t_prev <= 6.2 s (one 83-sample row lasts
    83 / 20.2 = 4.11 s; the second-resolution time tags give 4 or 5 s steps;
    6.2 s is 1.5 x the row duration). Otherwise it starts a new session.
    A dropped malformed / out-of-range / all-zero row ends the session; a
    dropped duplicate row is transparent.
  * sessions with fewer than 6 rows (498 values) are dropped as short
  * sessions whose most common value has a share >= 0.90 are dropped as
    near-constant
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_viking2_seis_highrate_velocity_i8"
SERIES_ID = "vl2_seis_highrate_x_velocity_i8"
CSV_NAME = "vpds_high_xdat.csv"
LBL_NAME = "vpds_high_xdat.lbl"
FMT_NAME = "vpds_high_xyzdat_format.txt"
LABEL_ROWS = 47361
N_READINGS = 83
N_FIELDS = 6 + N_READINGS
SOL_SECONDS = 88775.24
MIN_STEP = 3.0
MAX_STEP = 6.2
MIN_ROWS = 6
MAX_MODE_SHARE = 0.90
MAX_BAD_FRACTION = 0.005


def parse_sessions(path: Path) -> tuple[dict, list[dict]]:
    """Return (row stats, sessions in archive order)."""
    stats = collections.Counter()
    seen: set[bytes] = set()
    last_rec = 0
    sessions: list[dict] = []
    cur: dict | None = None
    prev_t: float | None = None  # time of previous kept row, None after a break
    with path.open("rb") as fh:
        for raw in fh:
            line = raw.rstrip(b"\r\n")
            if not line.strip():
                stats["blank_lines"] += 1
                continue
            stats["rows"] += 1
            parts = line.split(b",")
            if len(parts) != N_FIELDS:
                stats["malformed_fieldcount"] += 1
                prev_t = None
                continue
            try:
                rec = int(parts[0])
                float(parts[1])
                sol, hh, mm, ss = (int(x) for x in parts[2:6])
                readings = [int(x) for x in parts[6:]]
            except ValueError:
                stats["malformed_parse"] += 1
                prev_t = None
                continue
            if sol < 0 or not (0 <= hh <= 24) or not (0 <= mm <= 59) or not (0 <= ss <= 60):
                stats["malformed_parse"] += 1
                prev_t = None
                continue
            if rec <= last_rec:
                raise SystemExit(f"{path.name}: ARCHIVED_RECORD_NUMBER {rec} not increasing after {last_rec}")
            last_rec = rec
            if min(readings) < -128 or max(readings) > 127:
                stats["out_of_range"] += 1
                prev_t = None
                continue
            if not any(readings):
                stats["zero_dropout_rows"] += 1
                prev_t = None
                continue
            payload = bytes(v & 0xFF for v in readings)
            key = parts[1].strip() + b"|%d,%d,%d,%d|" % (sol, hh, mm, ss) + payload
            if key in seen:
                stats["duplicate_rows"] += 1
                continue
            seen.add(key)
            stats["kept_rows"] += 1
            t = sol * SOL_SECONDS + hh * 3600 + mm * 60 + ss
            if cur is not None and prev_t is not None and MIN_STEP <= t - prev_t <= MAX_STEP:
                cur["chunks"].append(payload)
                cur["last_record"] = rec
                cur["end_t"] = t
            else:
                cur = {
                    "chunks": [payload],
                    "first_record": rec,
                    "last_record": rec,
                    "sol": sol,
                    "start": (hh, mm, ss),
                    "seismic_sol": parts[1].strip().decode("ascii"),
                    "start_t": t,
                    "end_t": t,
                }
                sessions.append(cur)
            prev_t = t
    stats["last_record"] = last_rec
    bad = stats["malformed_fieldcount"] + stats["malformed_parse"] + stats["out_of_range"]
    if stats["rows"] == 0 or bad > MAX_BAD_FRACTION * stats["rows"]:
        raise SystemExit(f"{path.name}: {bad} malformed/out-of-range rows of {stats['rows']} exceeds {MAX_BAD_FRACTION:.1%}")
    stats["sessions"] = len(sessions)
    return dict(stats), sessions


def signed(b: int) -> int:
    return b - 256 if b > 127 else b


def sample_stats(payload: bytes) -> dict:
    counts = collections.Counter(payload)
    mode_byte, mode_count = counts.most_common(1)[0]
    return {
        "min": signed(min(counts, key=signed)),
        "max": signed(max(counts, key=signed)),
        "distinct_values": len(counts),
        "mode_value": signed(mode_byte),
        "mode_share": round(mode_count / len(payload), 6),
        "mode_count": mode_count,
    }


def select_sessions(sessions) -> tuple[list[tuple[dict, bytes, dict]], collections.Counter]:
    chosen = []
    dropped = collections.Counter()
    for sess in sessions:
        nrows = len(sess["chunks"])
        if nrows < MIN_ROWS:
            dropped["short_sessions"] += 1
            dropped["short_session_rows"] += nrows
            continue
        payload = b"".join(sess["chunks"])
        st = sample_stats(payload)
        if st["mode_count"] >= MAX_MODE_SHARE * len(payload):
            dropped["near_constant_sessions"] += 1
            dropped["near_constant_rows"] += nrows
            continue
        chosen.append((sess, payload, st))
    return chosen, dropped


def sample_name(sess: dict) -> str:
    hh, mm, ss = sess["start"]
    return f"x_sol{sess['sol']:04d}_{hh:02d}{mm:02d}{ss:02d}_r{sess['first_record']:06d}.bin"


def check_label(path: Path) -> None:
    text = path.read_text(encoding="ascii", errors="replace")
    want = {
        "FILE_RECORDS": str(LABEL_ROWS),
        "ROWS": str(LABEL_ROWS),
        "FIELDS": "7",
        "ITEMS": str(N_READINGS),
        "FIELD_DELIMITER": '"COMMA"',
        "DATA_SET_ID": '"VL2-M-SEIS-5-RDR-V1.0"',
        "PRODUCT_ID": '"VPDS_HIGH_XDAT"',
        "^SPREADSHEET": '"VPDS_HIGH_XDAT.CSV"',
    }
    for key, value in want.items():
        found = re.findall(rf"^\s*{re.escape(key)}\s*=\s*(\S+)", text, re.MULTILINE)
        if value not in found:
            raise SystemExit(f"{path.name}: expected {key} = {value}, found {found}")
    if "X_AXIS_READINGS" not in text or "High-rate" not in text:
        raise SystemExit(f"{path.name}: missing X_AXIS_READINGS field or High-rate description")


def cmd_validate(args) -> int:
    download_dir = Path(args.download_dir)
    fmt = (download_dir / FMT_NAME).read_text(encoding="ascii", errors="replace")
    fmt_flat = " ".join(fmt.split())
    for needle in ("7 bit signed", "83 columns", "20.2 samples per second"):
        if needle not in fmt_flat:
            raise SystemExit(f"format document lacks '{needle}'")
    check_label(download_dir / LBL_NAME)
    stats, sessions = parse_sessions(download_dir / CSV_NAME)
    if abs(stats["rows"] - LABEL_ROWS) > 0.01 * LABEL_ROWS:
        raise SystemExit(f"{stats['rows']} rows, label declares {LABEL_ROWS}")
    if stats["kept_rows"] < 0.9 * LABEL_ROWS:
        raise SystemExit(f"only {stats['kept_rows']} rows kept of {LABEL_ROWS}")
    values = collections.Counter()
    for sess in sessions:
        for chunk in sess["chunks"]:
            values.update(chunk)
    vmin = signed(min(values, key=signed))
    vmax = signed(max(values, key=signed))
    if len(values) < 100 or vmin > -64 or vmax < 63:
        raise SystemExit(f"degenerate value range ({len(values)} distinct, {vmin}..{vmax})")
    stats.update({"distinct_values": len(values), "min_value": vmin, "max_value": vmax,
                  "label_rows_match": stats["rows"] == LABEL_ROWS})
    print(f"validate x: {json.dumps(stats, sort_keys=True)}")
    (download_dir / "validation.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for directory in (index_dir, filtered_dir):
        directory.mkdir(parents=True, exist_ok=True)
    if sample_dir.exists():
        for old in sample_dir.glob("*.bin"):
            old.unlink()
    sample_dir.mkdir(parents=True, exist_ok=True)
    stats, sessions = parse_sessions(download_dir / CSV_NAME)
    chosen, dropped = select_sessions(sessions)
    stats.update(dropped)
    stats["samples"] = len(chosen)
    stats["emitted_rows"] = sum(len(s["chunks"]) for s, _, _ in chosen)
    print(f"build x: {json.dumps(stats, sort_keys=True)}")
    rows = []
    for sess, payload, st in chosen:
        path = sample_dir / sample_name(sess)
        if path.exists():
            raise SystemExit(f"duplicate sample name {path.name}")
        path.write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "axis": "x",
            "sol": sess["sol"],
            "start_local_time": "%02d:%02d:%02d" % sess["start"],
            "start_seismic_sol": sess["seismic_sol"],
            "rows": len(sess["chunks"]),
            "span_seconds": round(sess["end_t"] - sess["start_t"] + N_READINGS / 20.2, 1),
            "first_archived_record": sess["first_record"],
            "last_archived_record": sess["last_record"],
            "source_file": CSV_NAME.upper(),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update({k: st[k] for k in ("min", "max", "distinct_values", "mode_value", "mode_share")})
        rows.append(row)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values = sorted(r["value_count"] for r in rows)
    shares = sorted(r["mode_share"] for r in rows)
    sols = sorted({r["sol"] for r in rows})
    summary = {
        "policy": {"min_rows": MIN_ROWS, "max_mode_share": MAX_MODE_SHARE, "max_bad_fraction": MAX_BAD_FRACTION,
                   "step_seconds": [MIN_STEP, MAX_STEP], "sol_seconds": SOL_SECONDS},
        "rows": stats,
        "totals": {
            "samples": len(rows),
            "values": sum(values),
            "bytes": sum(values),
            "median_values": values[len(values) // 2] if values else 0,
            "min_values": values[0] if values else 0,
            "max_values": values[-1] if values else 0,
            "distinct_sols": len(sols),
            "first_sol": sols[0] if sols else None,
            "last_sol": sols[-1] if sols else None,
            "mode_share_median": shares[len(shares) // 2] if shares else 0,
            "mode_share_max": shares[-1] if shares else 0,
            "samples_mode_share_above_0.75": sum(1 for s in shares if s > 0.75),
        },
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build totals: {json.dumps(summary['totals'], sort_keys=True)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_val = sub.add_parser("validate")
    p_val.add_argument("--download-dir", required=True)
    p_build = sub.add_parser("build")
    p_build.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    return {"validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
