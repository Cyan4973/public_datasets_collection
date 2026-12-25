#!/usr/bin/env python3
"""Parse every pinned pressure-flow-circum-cpap 1.0.0 processed trial CSV and
emit one raw little-endian float64 sample per trial: the 'Flow [L/s]' column
(located by header name) of every row, in stored time order.

Rules (verify.sh re-derives them with its own parser):
- every file must carry exactly the pinned 7-column header and every row must
  have 7 fields; otherwise fatal;
- a trial is excluded whole (listed in ingest_stats.json) if any Flow token is
  not a finite decimal number, if it has no rows, or if its stored Flow values
  are all bit-identical;
- '-0' tokens are kept as IEEE-754 negative zero (what float('-0') returns),
  '0' as positive zero: the publisher's sign of zero is preserved, no
  normalisation;
- Time tokens off the 0.01 s lattice from 0 are recorded, not fatal."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
import shutil
import struct
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpap_pins as P  # noqa: E402
import cpap_synth as S  # noqa: E402

NUM_RE = re.compile(r"-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?")
HEADER_FIELDS = P.HEADER.split(",")
FLOW_IDX = HEADER_FIELDS.index(P.FLOW_COLUMN)
TIME_IDX = HEADER_FIELDS.index("Time [s]")


def parse_trial(text: str, label: str) -> dict:
    eol = "crlf" if "\r\n" in text else "lf"
    rows = list(csv.reader(io.StringIO(text, newline="")))
    if not rows or rows[0] != HEADER_FIELDS:
        raise ValueError(f"{label}: header is not {P.HEADER!r}: {rows[0] if rows else None!r}")
    body = rows[1:]
    flow: list[float] = []
    bad_tokens: list[list] = []
    time_off: list[list] = []
    for i, r in enumerate(body):
        if len(r) != len(HEADER_FIELDS):
            raise ValueError(f"{label}: row {i + 1} has {len(r)} fields")
        tok = r[FLOW_IDX]
        if NUM_RE.fullmatch(tok) is None or not math.isfinite(float(tok)):
            bad_tokens.append([i + 1, tok])
            continue
        flow.append(float(tok))
        try:
            ok = Decimal(r[TIME_IDX]) == Decimal(i) / 100
        except ArithmeticError:
            ok = False
        if not ok:
            time_off.append([i + 1, r[TIME_IDX]])
    return {"flow": flow, "rows": len(body), "bad_tokens": bad_tokens, "time_off": time_off,
            "eol": eol, "final_newline": text.endswith("\n")}


def pack_le(values: list[float]) -> bytes:
    return struct.pack(f"<{len(values)}d", *values)


def sample_stats(payload: bytes) -> dict:
    stored = struct.unpack(f"<{len(payload) // 8}d", payload)
    words = [payload[i:i + 8] for i in range(0, len(payload), 8)]
    n = len(stored)
    reps = sum(1 for a, b in zip(words, words[1:]) if a == b)
    return {
        "value_count": n,
        "min": min(stored),
        "max": max(stored),
        "distinct_values": len(set(words)),
        "zero_count": sum(1 for v in stored if v == 0.0),
        "negative_zero_count": sum(1 for v in stored if v == 0.0 and math.copysign(1.0, v) < 0),
        "repeat_prev_share": round(reps / (n - 1), 6) if n > 1 else 0.0,
    }


def classify(r: dict) -> str | None:
    if r["bad_tokens"]:
        return f"non-numeric Flow token(s), first {r['bad_tokens'][0]}"
    if not r["flow"]:
        return "no rows"
    if len(set(pack_le(r["flow"])[i:i + 8] for i in range(0, 8 * len(r["flow"]), 8))) < 2:
        return "constant Flow"
    return None


def self_test() -> None:
    text, exp, toks = S.synthetic_trial(seed=11, n=3000)
    r = parse_trial(text, "synth")
    assert pack_le(r["flow"]) == pack_le(exp) and r["rows"] == 3000, "self-test: parse mismatch"
    assert r["time_off"] == [] and r["bad_tokens"] == [] and r["eol"] == "crlf" and r["final_newline"]
    assert classify(r) is None
    i0 = toks.index("-0")
    assert math.copysign(1.0, r["flow"][i0]) == -1.0, "self-test: '-0' must stay -0.0"
    j0 = toks.index("0")
    assert math.copysign(1.0, r["flow"][j0]) == 1.0
    assert any("e" in t for t in toks), "self-test: synthetic exponent tokens missing"
    rl = parse_trial(S.synthetic_trial(seed=11, n=3000, eol="\n")[0], "lf")
    assert pack_le(rl["flow"]) == pack_le(exp) and rl["eol"] == "lf"
    assert pack_le([0.276122406976643, -0.0]) == bytes.fromhex("3714ea50fdabd13f") + bytes.fromhex("0000000000000080"), \
        pack_le([0.276122406976643, -0.0]).hex()
    lines = text.split("\r\n")
    f = lines[7].split(",")
    nan_row = "\r\n".join(lines[:7] + [",".join(f[:2] + ["NaN"] + f[3:])] + lines[8:])
    assert classify(parse_trial(nan_row, "nan")).startswith("non-numeric")
    blank = "\r\n".join(lines[:7] + [",".join(f[:2] + [""] + f[3:])] + lines[8:])
    assert classify(parse_trial(blank, "blank")).startswith("non-numeric")
    shifted = "\r\n".join(lines[:7] + [",".join(["9.99"] + f[1:])] + lines[8:])
    assert parse_trial(shifted, "t")["time_off"] == [[7, "9.99"]]
    const = "\r\n".join([lines[0]] + [",".join([S.fmt_time(i), "1", "0.5", "0", "1", "1", "0"]) for i in range(50)]) + "\r\n"
    assert classify(parse_trial(const, "const")) == "constant Flow"
    for bad in (text.replace(S.HEADER, S.HEADER.replace("Flow [L/s]", "Flow [l/s]"), 1),
                "\r\n".join(lines[:7] + [",".join(f[:6])] + lines[8:])):
        try:
            parse_trial(bad, "bad")
        except ValueError:
            continue
        raise AssertionError("self-test: malformed trial accepted")
    st = sample_stats(pack_le([1.0, 1.0, 0.0, -0.0, -0.0, 2.0]))
    assert st["distinct_values"] == 4 and st["zero_count"] == 3 and st["negative_zero_count"] == 2
    assert st["repeat_prev_share"] == 0.4, st
    print("build self-test ok (synthetic CRLF/LF trials, header-located Flow, exponent tokens, signed zeros, "
          "LE float64 bytes, non-numeric/constant exclusion, malformed rejection)")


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
    for rel, subj, peep, btype, size, sha in P.TRIAL_PINS:
        raw = (args.download_dir / rel).read_bytes()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            raise SystemExit(f"{rel}: size/SHA-256 differs from pin")
        r = parse_trial(raw.decode("ascii"), rel)
        per_trial.append({"file": rel, "rows": r["rows"], "eol": r["eol"], "final_newline": r["final_newline"],
                          "bad_flow_tokens": len(r["bad_tokens"]), "time_off_lattice_rows": len(r["time_off"]),
                          "time_off_first": r["time_off"][:3]})
        reason = classify(r)
        if reason:
            excluded.append({"file": rel, "reason": reason})
            print(f"excluded {rel}: {reason}")
            continue
        payload = pack_le(r["flow"])
        out = out_dir / f"{peep}cmH2O_{btype}_S{subj:02d}.bin"
        out.write_bytes(payload)
        st = sample_stats(payload)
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
            "source_column": P.FLOW_COLUMN,
            "subject": subj,
            "peep_cmh2o": peep,
            "breath_type": btype,
            "sampling_hz": 100,
            "unit": "L/s",
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "zero_count": st["zero_count"],
            "negative_zero_count": st["negative_zero_count"],
            "repeat_prev_share": st["repeat_prev_share"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })

    with args.index.open("w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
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
        "time_off_lattice_files": [{"file": t["file"], "rows": t["time_off_lattice_rows"], "first": t["time_off_first"]}
                                   for t in per_trial if t["time_off_lattice_rows"]],
        "global_min_lps": min(r["min"] for r in rows_out),
        "global_max_lps": max(r["max"] for r in rows_out),
        "zero_count": sum(r["zero_count"] for r in rows_out),
        "negative_zero_count": sum(r["negative_zero_count"] for r in rows_out),
        "per_trial": per_trial,
    }
    args.stats.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"{P.SERIES_ID}: {len(rows_out)} samples, {total_values} values, {total_bytes} bytes, "
          f"excluded {len(excluded)}, median {stats['median_values']} values, min {stats['min_values']}, "
          f"max {stats['max_values']}")
    print(f"Flow range [{stats['global_min_lps']}, {stats['global_max_lps']}] L/s; zeros {stats['zero_count']} "
          f"(negative {stats['negative_zero_count']}); time-lattice anomalies in "
          f"{len(stats['time_off_lattice_files'])} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
