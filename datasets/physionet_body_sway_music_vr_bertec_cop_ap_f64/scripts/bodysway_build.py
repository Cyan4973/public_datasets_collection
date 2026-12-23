#!/usr/bin/env python3
"""Parse every pinned body-sway-music-vr 1.0.0 trial CSV and emit one raw
little-endian float64 sample per trial: the CoPy column (anterior-posterior
centre of pressure, m) of every row in file (time) order. Writes the sample
index and ingest stats.

Keep rule (verify.sh re-derives it independently):
- a trial is excluded whole if it has fewer than MIN_ROWS rows, if any row has
  Fz < FZ_MIN_N (subject partly off the plate: CoP = M/Fz is ill-conditioned),
  or if its CoPy values are all equal;
- malformed rows, wrong header, non-finite values, a Time column that does not
  start at 0.000000, leaves the exact 1 ms lattice or fails to increase strictly,
  or a CoPy that differs from Mx/Fz by more
  than IDENTITY_TOL_M on any row of a kept trial are fatal."""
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
import bodysway_pins as P  # noqa: E402
import bodysway_synth as S  # noqa: E402

MIN_ROWS = 1000
FZ_MIN_N = 100.0
IDENTITY_TOL_M = 1e-6


def condition_meta(cond: str) -> dict:
    if cond.startswith("EC"):
        visual, rest = "eyes_closed", cond[2:]
    elif cond.startswith("WO"):
        visual, rest = "vr_static", cond[2:]
    else:
        visual, rest = "vr_translating_ap_0p1hz", cond[1:]
    music = {"L1": "jupiter_loudness_0p1hz", "L2": "jupiter_loudness_0p25hz",
             "R": "jupiter_unmodified", "N": "no_music"}[rest]
    return {"visual": visual, "music": music}


def parse_trial(text: str, label: str) -> dict:
    if not text.startswith(P.HEADER + "\r\n"):
        raise ValueError(f"{label}: bad header")
    if not text.endswith("\r\n"):
        raise ValueError(f"{label}: no final CRLF")
    lines = text[:-2].split("\r\n")[1:]
    cop: list[float] = []
    fz_min = math.inf
    max_dev = 0.0
    gaps: list[list[int]] = []
    prev_ms = -1
    for i, line in enumerate(lines):
        if "\r" in line or "\n" in line:
            raise ValueError(f"{label}: stray line break in row {i + 1}")
        f = line.split(",")
        if len(f) != 6:
            raise ValueError(f"{label}: row {i + 1} has {len(f)} fields")
        sec, dot, frac = f[0].partition(".")
        if not (dot and sec.isdigit() and len(frac) == 6 and frac.isdigit() and frac.endswith("000")):
            raise ValueError(f"{label}: row {i + 1} Time {f[0]!r} is off the 1 ms lattice")
        ms = int(sec) * 1000 + int(frac[:3])
        if i == 0 and ms != 0:
            raise ValueError(f"{label}: Time does not start at 0.000000")
        if ms <= prev_ms:
            raise ValueError(f"{label}: row {i + 1} Time {f[0]!r} does not increase")
        if i > 0 and ms != prev_ms + 1:
            gaps.append([i + 1, prev_ms, ms])
        prev_ms = ms
        v = [float(x) for x in f]
        for x in v:
            if not math.isfinite(x):
                raise ValueError(f"{label}: row {i + 1} non-finite value")
        fz, mx, cy = v[1], v[2], v[5]
        if fz < fz_min:
            fz_min = fz
        if fz >= FZ_MIN_N:
            dev = abs(mx / fz - cy)
            if dev > max_dev:
                max_dev = dev
        cop.append(cy)
    return {"cop": cop, "rows": len(lines), "fz_min": fz_min, "identity_max_dev": max_dev,
            "time_gaps": gaps}


def pack_le(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def sample_stats(values: list[float]) -> dict:
    stored = struct.unpack(f"<{len(values)}d", pack_le(values))
    n = len(stored)
    reps = sum(1 for a, b in zip(stored, stored[1:]) if a == b)
    return {
        "value_count": n,
        "min": min(stored),
        "max": max(stored),
        "distinct_values": len(set(stored)),
        "repeat_prev_share": round(reps / (n - 1), 6) if n > 1 else 0.0,
    }


def self_test() -> None:
    text, exp, fzmin = S.synthetic_trial(seed=7, n=2500, negative_zero_row=1700)
    r = parse_trial(text, "synth")
    assert r["cop"] == exp and r["rows"] == 2500 and r["fz_min"] == fzmin, "self-test: parse mismatch"
    assert r["identity_max_dev"] <= IDENTITY_TOL_M, r["identity_max_dev"]
    assert r["time_gaps"] == [], r["time_gaps"]
    ls = text.split("\r\n")
    last = ls[-2].split(",")
    jumped = "\r\n".join(ls[:-2] + [",".join(["2.503000"] + last[1:])] + ls[-1:])
    assert parse_trial(jumped, "jump")["time_gaps"] == [[2500, 2498, 2503]], "self-test: forward Time step not recorded"
    assert math.copysign(1.0, r["cop"][1700]) == -1.0, "self-test: -0.000000 must stay -0.0"
    raw = pack_le([0.081639, -0.5])
    assert raw == bytes.fromhex("3f0114234be6b43f") + bytes.fromhex("000000000000e0bf"), raw.hex()
    lines = text.split("\r\n")
    bads = []
    f = lines[5].split(",")
    bads.append("\r\n".join(lines[:5] + [",".join(f[:5] + ["nan"])] + lines[6:]))
    bads.append("\r\n".join(lines[:5] + [",".join(f[:5])] + lines[6:]))
    bads.append("\r\n".join(lines[:5] + [",".join(["9.999000"] + f[1:])] + lines[6:]))
    bads.append(text.replace(S.HEADER, "Time,Fz,Mx,My,CoPy,CoPx", 1))
    bads.append(text[:-2])
    for bad in bads:
        try:
            parse_trial(bad, "bad")
        except ValueError:
            continue
        raise AssertionError("self-test: malformed trial accepted")
    st = sample_stats([1.0, 1.0, 2.0, 2.0, 3.0])
    assert st["repeat_prev_share"] == 0.5 and st["distinct_values"] == 3
    assert condition_meta("WOL2") == {"visual": "vr_static", "music": "jupiter_loudness_0p25hz"}
    assert condition_meta("WN") == {"visual": "vr_translating_ap_0p1hz", "music": "no_music"}
    print("build self-test ok (synthetic CRLF trial, 1 ms lattice + forward-step record, CoPy=Mx/Fz identity, -0.0, LE float64, malformed rejection)")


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
    out_dir = args.samples_root / P.SERIES_ID
    out_dir.mkdir(parents=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)

    rows_out: list[dict] = []
    per_trial: list[dict] = []
    excluded: list[dict] = []
    total_values = total_bytes = 0
    for rel, subj, cond, size, sha in P.TRIAL_PINS:
        raw = (args.download_dir / rel).read_bytes()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            raise SystemExit(f"{rel}: size/SHA-256 differs from pin")
        r = parse_trial(raw.decode("ascii"), rel)
        entry = {"file": rel, "subject": subj, "condition": cond, "rows": r["rows"],
                 "fz_min": r["fz_min"], "identity_max_dev": r["identity_max_dev"],
                 "time_gaps": r["time_gaps"]}
        per_trial.append(entry)
        reason = None
        if r["rows"] < MIN_ROWS:
            reason = f"rows {r['rows']} < {MIN_ROWS}"
        elif r["fz_min"] < FZ_MIN_N:
            reason = f"min Fz {r['fz_min']} N < {FZ_MIN_N} N"
        elif len(set(r["cop"])) < 2:
            reason = "constant CoPy"
        if reason:
            excluded.append({"file": rel, "reason": reason})
            print(f"excluded {rel}: {reason}")
            continue
        if r["identity_max_dev"] > IDENTITY_TOL_M:
            raise SystemExit(f"{rel}: |Mx/Fz - CoPy| reaches {r['identity_max_dev']} m > {IDENTITY_TOL_M}")
        payload = pack_le(r["cop"])
        name = f"S{subj:02d}_{cond}.bin"
        out = out_dir / name
        out.write_bytes(payload)
        st = sample_stats(r["cop"])
        total_values += st["value_count"]
        total_bytes += len(payload)
        rows_out.append({
            "dataset_id": P.DATASET_ID,
            "series_id": P.SERIES_ID,
            "sample_path": str(out.relative_to(args.data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": st["value_count"],
            "float_format": "ieee754",
            "source_file": rel,
            "source_column": "CoPy",
            "subject": subj,
            "condition": cond,
            **condition_meta(cond),
            "sampling_hz": 1000,
            "unit": "m",
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "repeat_prev_share": st["repeat_prev_share"],
            "fz_min_n": r["fz_min"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })

    with args.index.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    short = [{"file": r["source_file"], "values": r["value_count"]} for r in rows_out if r["value_count"] < 59000]
    stats = {
        "dataset_id": P.DATASET_ID,
        "series_id": P.SERIES_ID,
        "trials_listed": len(P.TRIAL_PINS),
        "sample_count": len(rows_out),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "excluded": excluded,
        "kept_short_trials_lt_59000": short,
        "time_steps_not_1ms": [{"file": t["file"], "gaps_row_prev_ms_ms": t["time_gaps"]}
                               for t in per_trial if t["time_gaps"]],
        "global_min_m": min(r["min"] for r in rows_out),
        "global_max_m": max(r["max"] for r in rows_out),
        "global_fz_min_n": min(t["fz_min"] for t in per_trial),
        "max_identity_dev_m": max(t["identity_max_dev"] for t in per_trial),
        "per_trial": per_trial,
    }
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"{P.SERIES_ID}: {len(rows_out)} samples, {total_values} values, {total_bytes} bytes, "
          f"excluded {len(excluded)}, median {stats['median_values']} values, min {stats['min_values']}")
    print(f"CoPy range [{stats['global_min_m']}, {stats['global_max_m']}] m; min Fz {stats['global_fz_min_n']} N; "
          f"max |Mx/Fz - CoPy| {stats['max_identity_dev_m']:.3g} m; short kept trials {short}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
