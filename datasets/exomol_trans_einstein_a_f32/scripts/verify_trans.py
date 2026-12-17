#!/usr/bin/env python3
"""Independent verifier for exomol_trans_einstein_a_f32 (pure standard library).

Does not import the build helper. It re-decodes every downloaded .trans.bz2
with bz2.open, parses each Einstein-A token with an integer mantissa/exponent
parser, re-derives every whole-dataset status, and checks that:
  * the kept set equals sources.tsv expected_status (when pinned) and the index;
  * every sample holds exactly the .def.json number of transitions, in file order;
  * every stored float32 equals the float32 rounding of the correctly rounded
    binary64 value of the token, and formats back to the token with %.4e;
  * values are positive, finite, float32-normal and not constant;
  * index rows (sizes, counts, stored-float32 min/max) and manifest totals match;
  * the f16/bf16 recoverability guard: the share of stored values exactly
    representable in IEEE binary16 or in bfloat16 is small (<= 5% overall,
    <= 50% in any dataset; a 16-bit-in-disguise source would be near 100%).
"""
from __future__ import annotations

import argparse
import array
import bz2
import csv
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "exomol_trans_einstein_a_f32"
SERIES_ID = "exomol_einstein_a_s1_f32"
F32_MIN_NORMAL = 2.0 ** -126
F32_MAX = struct.unpack("<f", b"\xff\xff\x7f\x7f")[0]
P = {1: 0.1, 2: 0.01, 3: 0.001}
QMAX, Z = 0.02, 5.0
NARROW_MAX_SHARE = 0.05       # aggregate share
NARROW_MAX_SHARE_DATASET = 0.5  # any single dataset
ORDER = ["trans_file_count", "trans_count", "row_format", "zero_value",
         "token_format", "f32_range", "lattice"]
DIGITS = b"0123456789"


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def parse_token(t: bytes):
    """Return (mantissa_int, exp10) for d.dddd[eE][+-]dd, or None."""
    if len(t) != 10 or t[1] != 46 or t[6] not in (69, 101) or t[7] not in (43, 45):
        return None
    digits = t[0:1] + t[2:6]
    if any(c not in DIGITS for c in digits) or t[8] not in DIGITS or t[9] not in DIGITS:
        return None
    if digits[0] == 48:
        return None
    e = (t[8] - 48) * 10 + (t[9] - 48)
    if t[7] == 45:
        e = -e
    return int(digits), e - 4


def value_of(m: int, e: int) -> float:
    # int -> float and int / int are correctly rounded in CPython
    return float(m * 10 ** e) if e >= 0 else m / 10 ** (-e)


def is_int(b: bytes) -> bool:
    return len(b) > 0 and all(c in DIGITS for c in b)


def rederive(path: Path, n_def: int, stored: array.array | None):
    n = bad_rows = zeros = bad_tok = oor = 0
    c = {1: 0, 2: 0, 3: 0}
    vals = array.array("f")
    roundtrip_bad = 0
    with bz2.open(path, "rb") as fh:
        for line in fh:
            p = line.split()
            if not p:
                continue
            n += 1
            if len(p) not in (3, 4) or not is_int(p[0]) or not is_int(p[1]):
                bad_rows += 1
                continue
            t = p[2]
            pt = parse_token(t)
            if pt is None:
                try:
                    z = float(t) == 0.0
                except ValueError:
                    z = False
                if z:
                    zeros += 1
                else:
                    bad_tok += 1
                continue
            m, e = pt
            m10 = m % 1000
            if m10 % 10 == 0:
                c[1] += 1
            if m10 % 100 == 0:
                c[2] += 1
            if m10 == 0:
                c[3] += 1
            v = value_of(m, e)
            if not (F32_MIN_NORMAL <= v <= F32_MAX):
                oor += 1
                continue
            vals.append(v)
            if stored is not None:
                i = len(vals) - 1
                if i < len(stored) and ("%.4e" % stored[i]).encode() != t.lower():
                    roundtrip_bad += 1
    reasons = set()
    if n != n_def:
        reasons.add("trans_count")
    if bad_rows:
        reasons.add("row_format")
    if zeros:
        reasons.add("zero_value")
    if bad_tok:
        reasons.add("token_format")
    if oor:
        reasons.add("f32_range")
    nt = n - bad_rows - zeros - bad_tok
    for k, pk in P.items():
        q = (c[k] / nt - pk) / (1 - pk) if nt else 1.0
        if q > QMAX + Z * math.sqrt(pk * (1 - pk) / max(nt, 1)) / (1 - pk):
            reasons.add("lattice")
    status = "keep" if not reasons else "exclude:" + "+".join(r for r in ORDER if r in reasons)
    return status, n, vals, roundtrip_bad


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe), Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    series = series[0]
    with open(recipe / "sources.tsv", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(root)) for p in sample_dir.glob("*.f32")}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: extra={sorted(on_disk - set(by_path))[:3]} missing={sorted(set(by_path) - on_disk)[:3]}")

    kept = 0
    total_vals = 0
    total_bytes = 0
    narrow_f16 = narrow_bf16 = 0
    pending = 0
    for r in sources:
        key = f"{r['iso_slug']}__{r['dataset']}"
        dj = json.loads((dl / "defjson" / r["defjson_url"].rsplit("/", 1)[1]).read_text())
        n_def = int(dj["dataset"]["transitions"]["number_of_transitions"])
        if n_def != int(r["n_transitions"]):
            fail(f"{key}: .def.json transitions {n_def} != sources.tsv {r['n_transitions']}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{int(r['sample_order']):03d}_{key}.f32"
        if not r["trans_url"]:
            status, n, vals, rt_bad, stored = "exclude:trans_file_count", 0, None, 0, None
        else:
            tp = dl / "trans" / r["trans_url"].rsplit("/", 1)[1]
            stored = None
            if (root / rel).is_file():
                stored = array.array("f")
                stored.frombytes((root / rel).read_bytes())
            status, n, vals, rt_bad = rederive(tp, n_def, stored)
        exp = r["expected_status"]
        if exp == "pending":
            pending += 1
        elif exp != status:
            fail(f"{key}: re-derived status {status} != pinned {exp}")
        if status != "keep":
            if rel in by_path:
                fail(f"{key}: excluded ({status}) but present in index")
            print(f"{key}: {status}")
            continue
        if rel not in by_path:
            fail(f"{key}: kept but missing from index")
        row = by_path[rel]
        if stored is None or len(stored) != n_def or len(vals) != n_def:
            fail(f"{key}: sample has {0 if stored is None else len(stored)} values, re-derived {len(vals)}, .def.json {n_def}")
        if stored.tobytes() != vals.tobytes():
            fail(f"{key}: stored float32 differ from independent re-parse")
        if rt_bad:
            fail(f"{key}: {rt_bad} stored values do not format back to their %.4e token")
        smin, smax = min(stored), max(stored)
        if not (smin > 0 and math.isfinite(smax)) or smin == smax:
            fail(f"{key}: degenerate or non-positive values min={smin} max={smax}")
        distinct = len(set(stored[:200000]))
        if distinct < 100:
            fail(f"{key}: only {distinct} distinct values in the first 200k")
        exp_row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                   "endianness": "little", "element_size_bytes": 4, "float_format": "ieee754",
                   "sample_size_bytes": 4 * n_def, "value_count": n_def, "min": smin, "max": smax,
                   "doi": r["doi"], "iso_slug": r["iso_slug"], "exomol_dataset": r["dataset"]}
        for k, v in exp_row.items():
            if row.get(k) != v:
                fail(f"{key}: index field {k}={row.get(k)!r} expected {v!r}")
        # f16 / bf16 recoverability guard
        u32 = array.array("I")
        u32.frombytes(stored.tobytes())
        nb = sum(1 for w in u32 if w & 0xFFFF == 0)
        nh = 0
        for x in stored:
            if 6.103515625e-05 <= x <= 65504.0:
                if struct.unpack("<e", struct.pack("<e", x))[0] == x:
                    nh += 1
        if max(nh, nb) > NARROW_MAX_SHARE_DATASET * n_def:
            fail(f"{key}: {max(nh, nb)} of {n_def} values exactly representable in a 16-bit float format")
        narrow_f16 += nh
        narrow_bf16 += nb
        kept += 1
        total_vals += n_def
        total_bytes += 4 * n_def
        print(f"{key}: keep n={n_def} min={smin:.4e} max={smax:.4e} f16_exact={nh} bf16_exact={nb}")

    if kept != len(index):
        fail(f"kept {kept} != index rows {len(index)}")
    if kept != series["sample_count"] or total_bytes != series["total_size_bytes"]:
        fail(f"realized samples={kept} bytes={total_bytes} != manifest sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    if total_vals < 10_000:
        fail("below the 10,000-value floor")
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if median < 1000:
        fail(f"median sample {median} values below 1,000")
    sf16, sbf16 = narrow_f16 / total_vals, narrow_bf16 / total_vals
    print(f"f16_recoverability: exact_in_binary16={narrow_f16} ({sf16:.6f}) exact_in_bfloat16={narrow_bf16} ({sbf16:.6f})")
    if sf16 > NARROW_MAX_SHARE or sbf16 > NARROW_MAX_SHARE:
        fail("too many values exactly representable in a 16-bit float format")
    print(f"verify OK: samples={kept} values={total_vals} bytes={total_bytes} median_values={median} pending_pins={pending}")


if __name__ == "__main__":
    main()
