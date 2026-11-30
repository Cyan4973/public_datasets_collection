#!/usr/bin/env python3
"""Viking Lander 2 seismometer event-mode envelope CSVs (VL2-M-SEIS-5-RDR-V1.0).

Subcommands:
  validate  download-time semantic checks of labels and CSV rows
  build     emit one uint8 sample per axis per sol + samples.jsonl

Row policy (shared by validate and build; verify.py re-implements it):
  * a row must have exactly 57 comma-separated fields: ARCHIVED_RECORD_NUMBER,
    SEISMIC_SOL, sol, hour, minute, second, then 51 envelope readings;
    otherwise it is dropped as malformed_fieldcount
  * every field must parse (integers; SEISMIC_SOL as a decimal), sol >= 0,
    otherwise malformed_parse
  * every reading must lie in 0..127 (7-bit unsigned), otherwise out_of_range
  * ARCHIVED_RECORD_NUMBER must strictly increase through the file (fatal)
  * a row whose (SEISMIC_SOL text, 51 readings) equals an earlier kept row of
    the same file is a restoration duplicate frame and is dropped
  * malformed + out-of-range rows above 0.5% of rows is fatal
Grouping: kept rows are grouped by DATA_ACQUISITION_SOL (field 3), in archive
record order. A group with fewer than 20 frames is dropped as a fragment; a
group whose most common reading exceeds 90% of its values is dropped as
near-constant. Every other group is one sample: the readings of its frames
concatenated in archive order, one byte per reading.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_viking2_seis_event_envelope_u8"
SERIES_ID = "vl2_seis_event_envelope_u8"
AXES = ("x", "y", "z")
LABEL_ROWS = 256087
N_READINGS = 51
N_FIELDS = 6 + N_READINGS
MAX_CODE = 127
MIN_FRAMES = 20
MAX_MODE_SHARE = 0.90
MAX_BAD_FRACTION = 0.005


def csv_name(axis: str) -> str:
    return f"vpds_event_{axis}amp.csv"


def lbl_name(axis: str) -> str:
    return f"vpds_event_{axis}amp.lbl"


def parse_axis(path: Path) -> tuple[dict, "collections.OrderedDict[int, dict]"]:
    stats = collections.Counter()
    seen: set[bytes] = set()
    last_rec = 0
    groups: dict[int, dict] = {}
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
                continue
            try:
                rec = int(parts[0])
                float(parts[1])
                sol = int(parts[2])
                for item in parts[3:6]:
                    int(item)
                readings = [int(item) for item in parts[6:]]
            except ValueError:
                stats["malformed_parse"] += 1
                continue
            if sol < 0:
                stats["malformed_parse"] += 1
                continue
            if min(readings) < 0 or max(readings) > MAX_CODE:
                stats["out_of_range"] += 1
                continue
            if rec <= last_rec:
                raise SystemExit(f"{path.name}: ARCHIVED_RECORD_NUMBER {rec} not increasing after {last_rec}")
            last_rec = rec
            frame = bytes(readings)
            key = parts[1].strip() + b"|" + frame
            if key in seen:
                stats["duplicate_frames"] += 1
                continue
            seen.add(key)
            stats["kept_rows"] += 1
            group = groups.get(sol)
            if group is None:
                group = groups[sol] = {"frames": [], "first_record": rec, "last_record": rec}
            group["frames"].append(frame)
            group["last_record"] = rec
    stats["last_record"] = last_rec
    bad = stats["malformed_fieldcount"] + stats["malformed_parse"] + stats["out_of_range"]
    if stats["rows"] == 0 or bad > MAX_BAD_FRACTION * stats["rows"]:
        raise SystemExit(f"{path.name}: {bad} malformed/out-of-range rows of {stats['rows']} exceeds {MAX_BAD_FRACTION:.1%}")
    ordered = collections.OrderedDict(sorted(groups.items()))
    return dict(stats), ordered


def sample_stats(payload: bytes) -> dict:
    counts = collections.Counter(payload)
    mode_value, mode_count = counts.most_common(1)[0]
    return {
        "min": min(payload),
        "max": max(payload),
        "distinct_values": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / len(payload), 6),
        "mode_count": mode_count,
    }


def select_samples(groups) -> tuple[list[tuple[int, dict, bytes, dict]], collections.Counter]:
    chosen = []
    dropped = collections.Counter()
    for sol, group in groups.items():
        frames = group["frames"]
        if len(frames) < MIN_FRAMES:
            dropped["fragment_groups"] += 1
            dropped["fragment_frames"] += len(frames)
            continue
        payload = b"".join(frames)
        st = sample_stats(payload)
        if st["mode_count"] > MAX_MODE_SHARE * len(payload):
            dropped["near_constant_groups"] += 1
            dropped["near_constant_frames"] += len(frames)
            continue
        chosen.append((sol, group, payload, st))
    return chosen, dropped


def check_label(path: Path, axis: str) -> None:
    text = path.read_text(encoding="ascii", errors="replace")
    want = {
        "FILE_RECORDS": str(LABEL_ROWS),
        "ROWS": str(LABEL_ROWS),
        "ITEMS": str(N_READINGS),
        "FIELD_DELIMITER": '"COMMA"',
        "DATA_SET_ID": '"VL2-M-SEIS-5-RDR-V1.0"',
        "NAME": None,
    }
    for key, value in want.items():
        if value is None:
            continue
        found = re.findall(rf"^\s*{key}\s*=\s*(\S+)", text, re.MULTILINE)
        if value not in found:
            raise SystemExit(f"{path.name}: expected {key} = {value}, found {found}")
    if f"{axis.upper()}_AXIS_ENVELOPE" not in text:
        raise SystemExit(f"{path.name}: missing field {axis.upper()}_AXIS_ENVELOPE")
    if f'"{csv_name(axis).upper()}"' not in text:
        raise SystemExit(f"{path.name}: ^SPREADSHEET does not point at {csv_name(axis).upper()}")


def cmd_validate(args) -> int:
    download_dir = Path(args.download_dir)
    fmt = (download_dir / "vpds_event_xyzamp_format.txt").read_text(encoding="ascii", errors="replace")
    if "7 bit unsigned" not in fmt or "51 columns" not in fmt:
        raise SystemExit("format document does not describe 51 x 7-bit unsigned envelope values")
    report = {}
    for axis in AXES:
        check_label(download_dir / lbl_name(axis), axis)
        stats, groups = parse_axis(download_dir / csv_name(axis))
        if abs(stats["rows"] - LABEL_ROWS) > 0.01 * LABEL_ROWS:
            raise SystemExit(f"{axis}: {stats['rows']} rows, label declares {LABEL_ROWS}")
        if stats["kept_rows"] < 0.9 * LABEL_ROWS:
            raise SystemExit(f"{axis}: only {stats['kept_rows']} rows kept")
        values = collections.Counter()
        for group in groups.values():
            for frame in group["frames"]:
                values.update(frame)
        if len(values) < 50 or max(values) < 64:
            raise SystemExit(f"{axis}: degenerate value range ({len(values)} distinct, max {max(values)})")
        stats["distinct_values"] = len(values)
        stats["max_value"] = max(values)
        stats["sols"] = len(groups)
        stats["label_rows_match"] = stats["rows"] == LABEL_ROWS
        report[axis] = stats
        print(f"validate {axis}: {json.dumps(stats, sort_keys=True)}")
    out = download_dir / "validation.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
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
    rows = []
    summary = {"axes": {}, "policy": {"min_frames": MIN_FRAMES, "max_mode_share": MAX_MODE_SHARE, "max_bad_fraction": MAX_BAD_FRACTION}}
    for axis in AXES:
        stats, groups = parse_axis(download_dir / csv_name(axis))
        chosen, dropped = select_samples(groups)
        stats.update(dropped)
        stats["sol_groups"] = len(groups)
        stats["samples"] = len(chosen)
        stats["emitted_frames"] = sum(len(g["frames"]) for _, g, _, _ in chosen)
        summary["axes"][axis] = stats
        print(f"build {axis}: {json.dumps(stats, sort_keys=True)}")
        for sol, group, payload, st in chosen:
            name = f"{axis}_sol{sol:04d}.bin"
            path = sample_dir / name
            path.write_bytes(payload)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(payload),
                "value_count": len(payload),
                "axis": axis,
                "sol": sol,
                "frames": len(group["frames"]),
                "first_archived_record": group["first_record"],
                "last_archived_record": group["last_record"],
                "source_file": csv_name(axis).upper(),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            row.update({k: st[k] for k in ("min", "max", "distinct_values", "mode_value", "mode_share")})
            rows.append(row)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values = sorted(r["value_count"] for r in rows)
    shares = sorted(r["mode_share"] for r in rows)
    summary["totals"] = {
        "samples": len(rows),
        "values": sum(values),
        "bytes": sum(values),
        "median_values": values[len(values) // 2] if values else 0,
        "min_values": values[0] if values else 0,
        "max_values": values[-1] if values else 0,
        "mode_share_median": shares[len(shares) // 2] if shares else 0,
        "mode_share_max": shares[-1] if shares else 0,
        "samples_mode_share_above_0.75": sum(1 for s in shares if s > 0.75),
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
