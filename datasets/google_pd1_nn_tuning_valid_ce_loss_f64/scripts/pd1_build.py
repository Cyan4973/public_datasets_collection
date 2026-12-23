#!/usr/bin/env python3
"""Build float64 PD1 WMT15 de-en Transformer validation curves, one per trial.

Streams the four published PD1 JSON Lines files (gzip), dedupes trials on
trial_dir (first occurrence in file order wins), keeps only rows of the
WMT15 de-en Transformer workload (study_group starting with
'wmt15_de_en_xfmr', hps.batch_size 64), and for every trial (one JSONL row,
the source's documented natural record) that has finite values in both
valid/ce_loss and valid/error_rate writes two raw little-endian float64
samples: that trial's valid/ce_loss curve and its valid/error_rate curve, in
logged (global_step) order. Only finite numeric values are kept.

Pure standard library.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import shutil
import statistics
import struct
import sys
from pathlib import Path

DATASET_ID = "google_pd1_nn_tuning_valid_ce_loss_f64"
FILES = [
    ("matched_phase0", "pd1_matched_phase0_results.jsonl.gz"),
    ("matched_phase1", "pd1_matched_phase1_results.jsonl.gz"),
    ("unmatched_phase0", "pd1_unmatched_phase0_results.jsonl.gz"),
    ("unmatched_phase1", "pd1_unmatched_phase1_results.jsonl.gz"),
]
SERIES = [
    ("valid_ce_loss_f64", "valid/ce_loss"),
    ("valid_error_rate_f64", "valid/error_rate"),
]
WORKLOAD_PREFIX = "wmt15_de_en_xfmr"
WORKLOAD_BATCH_SIZE = 64


def is_degenerate(vals: list[float]) -> bool:
    """Constant, or fewer distinct values than min(50, n // 2)."""
    distinct = len(set(vals))
    return distinct <= 1 or distinct < min(50, len(vals) // 2)


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_")


def as_curve(value, field: str, trial: str) -> list:
    """Return the raw per-evaluation list for a field (scalar -> 1-element)."""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [value]
    raise SystemExit(f"FATAL: unexpected {field} type {type(value).__name__} in trial {trial}")


def finite_values(curve: list, field: str, trial: str) -> tuple[list[float], int]:
    kept: list[float] = []
    dropped = 0
    for v in curve:
        if v is None:
            dropped += 1
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise SystemExit(f"FATAL: non-numeric {field} element {v!r} in trial {trial}")
        f = float(v)
        if not math.isfinite(f):
            dropped += 1
            continue
        kept.append(f)
    return kept, dropped


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()

    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir)
    data_root = Path(args.data_root).resolve()
    index_path = Path(args.index)
    stats_path = Path(args.stats)

    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    for sid, _ in SERIES:
        (samples_dir / sid).mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    seen_trials: set[str] = set()
    used_names: set[str] = set()
    curve_digests: dict[str, set[str]] = {sid: set() for sid, _ in SERIES}
    duplicate_curves = {sid: 0 for sid, _ in SERIES}
    rows_out: list[dict] = []
    file_stats = {}
    status_all: dict[str, int] = {}
    status_emitted: dict[str, int] = {}
    wmt_trials = 0
    wmt_null_curves = 0
    dropped_total = {sid: 0 for sid, _ in SERIES}
    lattice_checked = 0
    lattice_failed = 0
    denominators: dict[str, int] = {}
    step_nonmonotone = 0
    lengths: list[int] = []
    degenerate_excluded: list[dict] = []

    for file_tag, name in FILES:
        path = downloads / name
        if not path.is_file():
            raise SystemExit(f"FATAL: missing download {path}")
        fs = {"rows": 0, "duplicate_trials_skipped": 0, "wmt_rows": 0, "wmt_trials_emitted": 0}
        with gzip.open(path, "rb") as fin:
            for row_no, line in enumerate(fin, 1):
                if not line.strip():
                    continue
                row = json.loads(line)
                fs["rows"] += 1
                trial = row.get("trial_dir")
                group = row.get("study_group")
                if not isinstance(trial, str) or not trial:
                    raise SystemExit(f"FATAL: {name}:{row_no} missing trial_dir")
                if not isinstance(group, str) or not group:
                    raise SystemExit(f"FATAL: {name}:{row_no} missing study_group")
                if trial in seen_trials:
                    fs["duplicate_trials_skipped"] += 1
                    continue
                seen_trials.add(trial)
                if not group.startswith(WORKLOAD_PREFIX):
                    continue
                bs = row.get("hps.batch_size")
                if bs != WORKLOAD_BATCH_SIZE:
                    raise SystemExit(f"FATAL: {name}:{row_no} WMT row with batch size {bs!r}")
                fs["wmt_rows"] += 1
                wmt_trials += 1
                status = str(row.get("status"))
                status_all[status] = status_all.get(status, 0) + 1

                kept = {}
                for sid, field in SERIES:
                    curve = as_curve(row.get(field), field, trial)
                    vals, dropped = finite_values(curve, field, trial)
                    kept[sid] = vals
                    dropped_total[sid] += dropped

                # k/N lattice diagnostic for error_rate (aligned raw lists only).
                er = as_curve(row.get("valid/error_rate"), "valid/error_rate", trial)
                den = as_curve(row.get("valid/denominator"), "valid/denominator", trial)
                if len(er) == len(den):
                    for e, d in zip(er, den):
                        if isinstance(e, (int, float)) and isinstance(d, (int, float)) \
                                and math.isfinite(e) and math.isfinite(d) and d > 0:
                            lattice_checked += 1
                            denominators[repr(d)] = denominators.get(repr(d), 0) + 1
                            k = e * d
                            if abs(k - round(k)) > max(1e-3, d * 6e-11):
                                lattice_failed += 1

                if not kept["valid_ce_loss_f64"] and not kept["valid_error_rate_f64"]:
                    wmt_null_curves += 1
                    continue
                if not kept["valid_ce_loss_f64"] or not kept["valid_error_rate_f64"]:
                    raise SystemExit(f"FATAL: trial {trial} has values in only one series")

                degen = [sid for sid, _ in SERIES if is_degenerate(kept[sid])]
                if degen:
                    degenerate_excluded.append({
                        "source_file": name, "source_row": row_no, "trial_dir": trial,
                        "status": status, "degenerate_series": degen,
                        "value_count": {sid: len(kept[sid]) for sid, _ in SERIES},
                        "distinct": {sid: len(set(kept[sid])) for sid, _ in SERIES},
                    })
                    continue

                steps = as_curve(row.get("global_step"), "global_step", trial)
                steps_num = [s for s in steps if isinstance(s, (int, float)) and not isinstance(s, bool)]
                if any(b <= a for a, b in zip(steps_num, steps_num[1:])):
                    step_nonmonotone += 1

                name_out = f"{file_tag}__r{row_no:05d}__{slug(trial)}"
                if name_out in used_names:
                    raise SystemExit(f"FATAL: sample name collision {name_out}")
                used_names.add(name_out)
                fs["wmt_trials_emitted"] += 1
                status_emitted[status] = status_emitted.get(status, 0) + 1
                lengths.append(len(kept["valid_ce_loss_f64"]))

                for sid, field in SERIES:
                    vals = kept[sid]
                    raw = struct.pack(f"<{len(vals)}d", *vals)
                    digest = hashlib.sha256(raw).hexdigest()
                    if digest in curve_digests[sid]:
                        duplicate_curves[sid] += 1
                    curve_digests[sid].add(digest)
                    p = samples_dir / sid / f"{name_out}.bin"
                    p.write_bytes(raw)
                    rows_out.append({
                        "dataset_id": DATASET_ID,
                        "series_id": sid,
                        "sample_id": name_out,
                        "sample_path": str(p.resolve().relative_to(data_root)),
                        "numeric_kind": "float",
                        "bit_width": 64,
                        "float_format": "ieee754",
                        "endianness": "little",
                        "element_size_bytes": 8,
                        "sample_size_bytes": len(raw),
                        "value_count": len(vals),
                        "source_file": name,
                        "source_row": row_no,
                        "source_field": field,
                        "trial_dir": trial,
                        "status": status,
                        "study_group": group,
                        "study_dir": row.get("study_dir"),
                        "hps_batch_size": bs,
                        "first_global_step": steps_num[0] if steps_num else None,
                        "last_global_step": steps_num[-1] if steps_num else None,
                        "min": min(vals),
                        "max": max(vals),
                        "sha256": digest,
                    })
        file_stats[name] = fs
        print(f"file={name} rows={fs['rows']} dup_skipped={fs['duplicate_trials_skipped']} "
              f"wmt_rows={fs['wmt_rows']} emitted={fs['wmt_trials_emitted']}", flush=True)

    with open(index_path, "w", encoding="utf-8") as out:
        for r in rows_out:
            out.write(json.dumps(r, sort_keys=True) + "\n")

    totals = {}
    for sid, _ in SERIES:
        srows = [r for r in rows_out if r["series_id"] == sid]
        totals[sid] = {
            "sample_count": len(srows),
            "total_values": sum(r["value_count"] for r in srows),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in srows),
            "median_values": statistics.median([r["value_count"] for r in srows]) if srows else 0,
            "min_value": min(r["min"] for r in srows) if srows else None,
            "max_value": max(r["max"] for r in srows) if srows else None,
            "dropped_nonfinite_elements": dropped_total[sid],
            "duplicate_curves": duplicate_curves[sid],
        }
    length_hist: dict[str, int] = {}
    for n in lengths:
        length_hist[str(n)] = length_hist.get(str(n), 0) + 1
    stats = {
        "dataset_id": DATASET_ID,
        "workload": {"study_group_prefix": WORKLOAD_PREFIX, "hps.batch_size": WORKLOAD_BATCH_SIZE},
        "files": file_stats,
        "unique_trials_all_workloads": len(seen_trials),
        "wmt_trials": wmt_trials,
        "wmt_trials_null_curves": wmt_null_curves,
        "wmt_status_all": status_all,
        "wmt_status_emitted": status_emitted,
        "trials_with_nonincreasing_global_step": step_nonmonotone,
        "degenerate_trials_excluded": degenerate_excluded,
        "trial_length_distribution": dict(sorted(length_hist.items(), key=lambda kv: int(kv[0]))),
        "error_rate_lattice": {"checked": lattice_checked, "failed": lattice_failed,
                               "denominators": denominators},
        "series_totals": totals,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sid, t in totals.items():
        print(f"series={sid} samples={t['sample_count']} values={t['total_values']} "
              f"bytes={t['total_size_bytes']} median_values={t['median_values']} "
              f"min={t['min_value']} max={t['max_value']} dup_curves={t['duplicate_curves']}")
    print(f"unique_trials={len(seen_trials)} wmt_trials={wmt_trials} null_curves={wmt_null_curves} "
          f"status_emitted={status_emitted} lattice_checked={lattice_checked} failed={lattice_failed} "
          f"denominators={denominators} nonmonotone_steps={step_nonmonotone} "
          f"degenerate_excluded={len(degenerate_excluded)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
