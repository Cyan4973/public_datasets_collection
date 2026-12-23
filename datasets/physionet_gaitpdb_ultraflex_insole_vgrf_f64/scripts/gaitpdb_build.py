#!/usr/bin/env python3
"""Parse every pinned gaitpdb 1.0.0 walk file and emit two raw little-endian
float64 samples per walk: column 2 (sensor L1, left heel, VGRF in N) and
column 18 (published total force under the left foot, N), each the full walk
in row (time) order. Writes the sample index and ingest stats."""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gaitpdb_pins as P  # noqa: E402
import gaitpdb_synth as S  # noqa: E402

SERIES = (
    ("gaitpdb_left_heel_l1_vgrf_f64", P.COL_L1),
    ("gaitpdb_left_foot_total_vgrf_f64", P.COL_LEFT_TOTAL),
)
HIGH_FILL_SHARE = 0.80


def parse_walk(text: str, label: str) -> tuple[list[float], list[float], float]:
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    l1: list[float] = []
    lt: list[float] = []
    max_dev = 0.0
    for i, line in enumerate(lines):
        f = line.split()
        if len(f) != P.N_FIELDS:
            raise ValueError(f"{label}: row {i + 1} has {len(f)} fields")
        vals = [float(f[c]) for c in range(1, P.N_FIELDS)]
        for v in vals:
            if not math.isfinite(v):
                raise ValueError(f"{label}: row {i + 1} non-finite value")
        a = float(f[P.COL_L1])
        b = float(f[P.COL_LEFT_TOTAL])
        dev = abs(sum(float(f[c]) for c in P.LEFT_SENSOR_COLS) - b)
        max_dev = max(max_dev, dev)
        l1.append(a)
        lt.append(b)
    return l1, lt, max_dev


def sample_stats(values: list[float]) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_v, mode_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "zero_share": round(counts.get(0.0, 0) / n, 6),
        "mode_value": mode_v,
        "mode_share": round(mode_n / n, 6),
    }


def pack_le(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def self_test() -> None:
    text, exp_l1, exp_lt = S.synthetic_walk(seed=11, n=1300)
    l1, lt, dev = parse_walk(text, "synth")
    assert l1 == exp_l1 and lt == exp_lt, "self-test: parsed doubles differ from expected"
    assert dev < 1e-9
    raw = pack_le([0.0, 9.24, -1.5])
    assert raw[:8] == b"\x00" * 8 and raw[8:16] == bytes.fromhex("7b14ae47e17a2240"), raw[8:16].hex()
    lines = text.split("\r\n")
    f = lines[4].split("\t")
    bad_inf = "\r\n".join(lines[:4] + ["\t".join(f[:2] + ["inf"] + f[3:])] + lines[5:])
    bad_ragged = "\r\n".join(lines[:4] + ["\t".join(f[:-1])] + lines[5:])
    for bad in (bad_inf, bad_ragged):
        try:
            parse_walk(bad, "bad")
        except ValueError:
            continue
        raise AssertionError("self-test: bad walk accepted")
    st = sample_stats([0.0] * 9 + [5.06])
    assert st["zero_share"] == 0.9 and st["distinct_values"] == 2 and st["mode_value"] == 0.0
    print("build self-test ok (synthetic 19-column walk text, CRLF, LE float64 packing, ragged rejection)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True, type=Path)
    ap.add_argument("--samples-root", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()

    self_test()
    if args.samples_root.exists():
        shutil.rmtree(args.samples_root)
    for sid, _ in SERIES:
        (args.samples_root / sid).mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows_out: list[dict] = []
    per_series = {sid: {"kept": [], "excluded": [], "high_fill": [], "values": 0, "bytes": 0} for sid, _ in SERIES}
    per_walk = []
    first_by_sha: dict[str, str] = {}
    source_duplicates: dict[str, str] = {}
    for pin in P.walk_rows():
        path = args.download_dir / pin["file"]
        raw = path.read_bytes()
        if len(raw) != pin["size"] or hashlib.sha256(raw).hexdigest() != pin["sha256"]:
            raise SystemExit(f"{pin['file']}: size/SHA-256 differs from pin")
        if pin["sha256"] in first_by_sha:
            # byte-identical copy of an earlier walk file in the release: not emitted
            source_duplicates[pin["file"]] = first_by_sha[pin["sha256"]]
            continue
        first_by_sha[pin["sha256"]] = pin["file"]
        l1, lt, dev = parse_walk(raw.decode("ascii"), pin["file"])
        if dev > P.SUM_TOLERANCE_N:
            raise SystemExit(f"{pin['file']}: column 18 deviates from sum of columns 2-9 by {dev}")
        walk_entry = {"file": pin["file"], "rows": len(l1), "sum_max_dev": dev}
        for (sid, col), values in zip(SERIES, (l1, lt)):
            st = sample_stats(values)
            walk_entry[sid] = st
            name = f"{pin['stem']}.bin"
            if st["distinct_values"] < 2:
                per_series[sid]["excluded"].append({"file": pin["file"], "reason": "constant", "value": st["min"]})
                continue
            payload = pack_le(values)
            out = args.samples_root / sid / name
            out.write_bytes(payload)
            if st["zero_share"] >= HIGH_FILL_SHARE:
                per_series[sid]["high_fill"].append({"file": pin["file"], "zero_share": st["zero_share"]})
            per_series[sid]["kept"].append(pin["file"])
            per_series[sid]["values"] += len(values)
            per_series[sid]["bytes"] += len(payload)
            rows_out.append({
                "dataset_id": P.DATASET_ID,
                "series_id": sid,
                "sample_path": str(out.relative_to(args.data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "float_format": "ieee754",
                "source_file": pin["file"],
                "source_column": col + 1,
                "study": pin["study"],
                "group": pin["group"],
                "subject": pin["subject"],
                "walk": pin["walk"],
                "sampling_hz": 100,
                "unit": "N",
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct_values"],
                "zero_share": st["zero_share"],
                "mode_value": st["mode_value"],
                "mode_share": st["mode_share"],
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
        per_walk.append(walk_entry)

    if source_duplicates != P.SOURCE_DUPLICATES:
        raise SystemExit(f"release duplicates {source_duplicates} differ from pinned {P.SOURCE_DUPLICATES}")
    with args.index.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {}
    for sid, _ in SERIES:
        ps = per_series[sid]
        counts = sorted(r["value_count"] for r in rows_out if r["series_id"] == sid)
        summary[sid] = {
            "sample_count": len(ps["kept"]),
            "total_values": ps["values"],
            "total_size_bytes": ps["bytes"],
            "median_values": counts[len(counts) // 2] if counts else 0,
            "min_values": counts[0] if counts else 0,
            "excluded": ps["excluded"],
            "high_fill_ge_0p80": ps["high_fill"],
        }
        print(f"{sid}: {len(ps['kept'])} samples, {ps['values']} values, {ps['bytes']} bytes, "
              f"excluded {len(ps['excluded'])}, zero-share>=0.80 {len(ps['high_fill'])}")
    stats = {
        "dataset_id": P.DATASET_ID,
        "walks_listed": len(P.WALK_PINS),
        "walks": len(per_walk),
        "source_duplicates_not_emitted": source_duplicates,
        "total_rows": sum(w["rows"] for w in per_walk),
        "max_sum_dev": max(w["sum_max_dev"] for w in per_walk),
        "series": summary,
        "per_walk": per_walk,
    }
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"source duplicates not emitted: {source_duplicates}")
    print(f"walks {len(per_walk)} of {len(P.WALK_PINS)}, rows {stats['total_rows']}, max |col18 - sum(cols 2-9)| = {stats['max_sum_dev']:.3g}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
