#!/usr/bin/env python3
"""Independently re-derive and check the PD1 WMT per-trial validation curves.

Re-reads the four JSON Lines files with a separate code path (text-mode gzip,
own dedupe, workload filter and sample naming), recomputes the expected
little-endian float64 byte stream of every (series, trial) sample as a SHA-256
digest plus value count, and compares against the files on disk, the sample
index, and the manifest totals. Rejects constant or degenerate samples
(distinct values below min(50, value_count // 2)) and out-of-range values
(negative cross-entropy, error rate outside [0, 1]).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "google_pd1_nn_tuning_valid_ce_loss_f64"
ORDERED_FILES = (
    "pd1_matched_phase0_results.jsonl.gz",
    "pd1_matched_phase1_results.jsonl.gz",
    "pd1_unmatched_phase0_results.jsonl.gz",
    "pd1_unmatched_phase1_results.jsonl.gz",
)
FIELD_OF = {"valid_ce_loss_f64": "valid/ce_loss", "valid_error_rate_f64": "valid/error_rate"}
MEDIAN_FLOOR = 1000
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format",
              "trial_dir", "status", "source_file", "study_dir", "hps_batch_size",
              "first_global_step", "last_global_step", "min", "max", "sha256")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def tag_of(name: str) -> str:
    m = re.fullmatch(r"pd1_(matched|unmatched)_(phase[01])_results\.jsonl\.gz", name)
    if not m:
        fail(f"unexpected file name {name}")
    return f"{m.group(1)}_{m.group(2)}"


def keep(value) -> list[float]:
    if value is None:
        return []
    seq = value if isinstance(value, list) else [value]
    out = []
    for v in seq:
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            fail(f"non-numeric element {v!r}")
        x = float(v)
        if x == x and x not in (math.inf, -math.inf):
            out.append(x)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)

    expected: dict[tuple[str, str], dict] = {}
    seen: set[str] = set()
    wmt = 0
    excluded = 0
    for name in ORDERED_FILES:
        tag = tag_of(name)
        with gzip.open(Path(args.downloads) / name, "rt", encoding="utf-8") as fin:
            for row_no, line in enumerate(fin, 1):
                if not line.strip():
                    continue
                rec = json.loads(line)
                tid = rec["trial_dir"]
                if tid in seen:
                    continue
                seen.add(tid)
                if not rec["study_group"].startswith("wmt15_de_en_xfmr"):
                    continue
                if rec.get("hps.batch_size") != 64:
                    fail(f"WMT trial {tid} with batch size {rec.get('hps.batch_size')!r}")
                wmt += 1
                curves = {sid: keep(rec.get(f)) for sid, f in FIELD_OF.items()}
                if not any(curves.values()):
                    continue
                if any(len(set(v)) <= 1 or len(set(v)) < min(50, len(v) // 2) for v in curves.values()):
                    excluded += 1
                    continue
                smp = "%s__r%05d__%s" % (tag, row_no, re.sub(r"[^A-Za-z0-9]+", "_", tid).strip("_"))
                for sid, vals in curves.items():
                    if (sid, smp) in expected:
                        fail(f"sample name collision {smp}")
                    expected[(sid, smp)] = {
                        "sha": hashlib.sha256(struct.pack("<%dd" % len(vals), *vals)).hexdigest(),
                        "n": len(vals), "distinct": len(set(vals)), "trial_dir": tid,
                    }
        print(f"reparsed {name} unique_trials_so_far={len(seen)} wmt_so_far={wmt}", flush=True)

    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    got = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "float" or r["bit_width"] != 64 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 8 or r["float_format"] != "ieee754":
            fail(f"bad index typing {r['sample_path']}")
        key = (r["series_id"], r["sample_id"])
        if key in got:
            fail(f"duplicate index row {key}")
        got[key] = r
    if set(got) != set(expected):
        fail(f"index/sample set mismatch: missing={sorted(set(expected) - set(got))[:5]} "
             f"extra={sorted(set(got) - set(expected))[:5]}")

    digests: dict[str, set[str]] = {sid: set() for sid in FIELD_OF}
    for key, r in sorted(got.items()):
        sid, smp = key
        e = expected[key]
        path = data_root / r["sample_path"]
        if path.name != f"{smp}.bin" or path.parent.name != sid:
            fail(f"unexpected sample path {path}")
        if r["trial_dir"] != e["trial_dir"]:
            fail(f"trial_dir mismatch {path}")
        raw = path.read_bytes()
        n = r["value_count"]
        if len(raw) != r["sample_size_bytes"] or len(raw) != 8 * n or n != e["n"] or n == 0:
            fail(f"size/count mismatch {path}")
        sha = hashlib.sha256(raw).hexdigest()
        if sha != e["sha"] or r["sha256"] != sha:
            fail(f"content mismatch {path}")
        if sha in digests[sid]:
            fail(f"duplicate curve {path}")
        digests[sid].add(sha)
        vals = array("d")
        vals.frombytes(raw)
        if sys.byteorder != "little":
            vals.byteswap()
        if not all(math.isfinite(v) for v in vals):
            fail(f"non-finite value stored in {path}")
        lo, hi = min(vals), max(vals)
        distinct = len(set(vals))
        if distinct != e["distinct"]:
            fail(f"distinct mismatch {path}")
        if lo == hi or distinct < min(50, n // 2):
            fail(f"constant/degenerate sample {path} n={n} distinct={distinct}")
        if sid == "valid_ce_loss_f64" and lo < 0:
            fail(f"negative cross-entropy in {path}: {lo}")
        if sid == "valid_error_rate_f64" and (lo < 0 or hi > 1):
            fail(f"error rate outside [0,1] in {path}: {lo}..{hi}")
        if r["min"] != lo or r["max"] != hi:
            fail(f"index min/max mismatch {path}")
    for smp in {s for (_, s) in got}:
        a, b = got[("valid_ce_loss_f64", smp)], got[("valid_error_rate_f64", smp)]
        if a["trial_dir"] != b["trial_dir"]:
            fail(f"series pairing mismatch {smp}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    for s in manifest["series"]:
        sid = s["id"]
        srows = [r for (k, _), r in got.items() if k == sid]
        n = len(srows)
        size = sum(r["sample_size_bytes"] for r in srows)
        med = statistics.median(r["value_count"] for r in srows)
        print(f"series={sid} samples={n} bytes={size} values={size // 8} median_values={med}")
        if s["sample_count"] != n or s["total_size_bytes"] != size:
            fail(f"manifest totals for {sid} ({s['sample_count']}, {s['total_size_bytes']}) != realized ({n}, {size})")
        if med < MEDIAN_FLOOR:
            fail(f"median sample below floor for {sid}")
    print(f"verify ok: unique_trials={len(seen)} wmt_trials={wmt} degenerate_excluded={excluded} emitted_trials={len(got) // 2}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
