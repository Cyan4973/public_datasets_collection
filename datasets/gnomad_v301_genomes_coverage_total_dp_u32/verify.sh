#!/usr/bin/env bash
# Independently re-derive every total_DP window from the downloaded ranges
# (Python gzip multi-member stream + own regex row parser, not
# scripts/gnomad_cov.py) and check the emitted samples, the index and the
# manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v301_genomes_coverage_total_dp_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import array
import gzip
import hashlib
import json
import multiprocessing
import os
import re
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = os.environ["DATASET_ID"]
recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
sample_dir = data_root / "samples" / DATASET_ID / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
LO, HI = 31_000_001, 32_250_000
N_GENOMES = 71702
FLOAT = rb"[0-9.]+(?:[eE][-+]?[0-9]+)?"
ROW = re.compile(rb"(chr[0-9XYM]+):([0-9]+)\t(" + FLOAT + rb")\t[0-9]+\t([0-9]+)(?:\t" + FLOAT + rb"){9}")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(w: dict) -> dict:
    rng = dl / "ranges" / f"{w['chrom']}_{w['range_start']}_{w['range_end']}.bgzf"
    raw = rng.read_bytes()
    if len(raw) != int(w["range_end"]) - int(w["range_start"]):
        fail(f"{rng.name}: wrong size")
    if w["sha256"] in ("", "-") or hashlib.sha256(raw).hexdigest() != w["sha256"]:
        fail(f"{rng.name}: sha256 does not match the windows.tsv pin")
    del raw
    want = w["chrom"].encode()
    vals = array.array("I")
    n_before = n_after = 0
    prev_pos = 0
    first_pos = last_pos = None
    gaps = 0
    pending = b""
    skip_first = True
    with gzip.open(rng, "rb") as fh:
        while True:
            buf = fh.read(1 << 24)
            if not buf:
                break
            buf = pending + buf
            cut = buf.rfind(b"\n")
            pending = buf[cut + 1:]
            for line in buf[:cut].split(b"\n"):
                if skip_first:
                    skip_first = False
                    continue
                m = ROW.fullmatch(line)
                if m is None:
                    fail(f"{rng.name}: malformed row {line[:80]!r}")
                if m.group(1) != want:
                    fail(f"{rng.name}: foreign contig row {line[:40]!r}")
                pos = int(m.group(2))
                if pos <= prev_pos:
                    fail(f"{rng.name}: locus {pos} not strictly increasing")
                prev_pos = pos
                if pos < LO:
                    n_before += 1
                    continue
                if pos > HI:
                    n_after += 1
                    continue
                if n_before == 0:
                    fail(f"{rng.name}: range does not start before the window")
                dp = int(m.group(4))
                if dp >= 1 << 32:
                    fail(f"{rng.name}: total_DP {dp} exceeds uint32")
                mean = float(m.group(3))
                if abs(mean * N_GENOMES - dp) > 6e-5 * mean * N_GENOMES + 1.0:
                    fail(f"{rng.name}: mean*{N_GENOMES} != total_DP at {pos}")
                if first_pos is None:
                    first_pos = pos
                elif pos != last_pos + 1:
                    gaps += 1
                last_pos = pos
                vals.append(dp)
    if n_after == 0:
        fail(f"{rng.name}: window not followed by rows past {HI}")
    if f"{w['chrom']}:{first_pos}" != w["first_locus"] or f"{w['chrom']}:{last_pos}" != w["last_locus"]:
        fail(f"{rng.name}: realized loci {first_pos}..{last_pos} differ from pins")
    stored = vals
    if sys.byteorder != "little":
        vals = array.array("I", vals)
        vals.byteswap()
    expect = vals.tobytes()
    out = sample_dir / f"{w['chrom']}.u32"
    got = out.read_bytes()
    if got != expect:
        fail(f"{out.name}: bytes differ from independent re-derivation")
    n = len(stored)
    if w["rows"] in ("", "-") or n != int(w["rows"]):
        fail(f"{w['chrom']}: {n} rows does not match the windows.tsv pin {w['rows']}")
    s = sorted(stored)
    deltas = sum(1 for a, b in zip(stored, stored[1:]) if a != b)
    return {"chrom": w["chrom"], "path": out.relative_to(data_root).as_posix(), "n": n,
            "bytes": len(got), "sha256": hashlib.sha256(got).hexdigest(),
            "zeros": stored.count(0), "gt16": sum(1 for v in stored if v > 65535),
            "distinct": len(set(stored)), "min": s[0], "max": s[-1], "median": s[n // 2],
            "change_fraction": deltas / max(1, n - 1), "gaps": gaps,
            "first_pos": first_pos, "last_pos": last_pos}


lines = (recipe_dir / "windows.tsv").read_text(encoding="ascii").splitlines()
head = lines[0].split("\t")
wins = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
if [w["chrom"] for w in wins] != CHROMS:
    fail("windows.tsv must list chr1..chr22, chrX")

rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows):
    fail("duplicate sample paths in index")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")


def safe_rederive(w: dict) -> dict:
    try:
        return rederive(w)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None


with multiprocessing.get_context("fork").Pool(min(8, os.cpu_count() or 1)) as pool:
    results = pool.map(safe_rederive, wins)

total_vals = total_gt16 = 0
seen_sha = set()
for res in results:
    row = by_path.get(res["path"])
    if row is None:
        fail(f"{res['path']}: missing from index")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 32, "little", 4):
        fail(f"{res['path']}: wrong numeric representation in index")
    if row["value_count"] != res["n"] or row["sample_size_bytes"] != res["bytes"] or res["bytes"] != 4 * res["n"]:
        fail(f"{res['path']}: index size mismatch")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != DATASET_ID or row["role"] != "primary":
        fail(f"{res['path']}: wrong ids/role in index")
    if row["sha256"] != res["sha256"] or row["min"] != res["min"] or row["max"] != res["max"]:
        fail(f"{res['path']}: index sha256/min/max mismatch")
    if (row["first_pos"], row["last_pos"], row["gap_count"]) != (res["first_pos"], res["last_pos"], res["gaps"]):
        fail(f"{res['path']}: index loci/gap mismatch")
    if res["sha256"] in seen_sha:
        fail(f"{res['path']}: duplicate sample content")
    seen_sha.add(res["sha256"])
    # Degenerate-sample guards: a real coverage window has hundreds of
    # thousands of distinct values, changes almost every base, and sits in
    # the millions (well above 16 bits).
    if (res["n"] < 500_000 or res["distinct"] < 10_000 or res["change_fraction"] < 0.5
            or res["max"] <= 65535 or res["median"] <= 65535 or res["zeros"] / res["n"] > 0.2):
        fail(f"{res['path']}: degenerate sample {res}")
    total_vals += res["n"]
    total_gt16 += res["gt16"]
    print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v)
                      for k, v in res.items() if k not in ("path", "sha256")}))

n = len(rows)
total = sum(r["sample_size_bytes"] for r in rows)
median = statistics.median(r["value_count"] for r in rows)
if n != len(CHROMS) or total < 100 * 1024 or median < 1000 or total > 1_000_000_000:
    fail(f"floor/cap: samples={n} bytes={total} median={median}")
if total_gt16 / total_vals < 0.5:
    fail(f"only {total_gt16 / total_vals:.3f} of values exceed 65535 (hollow 32-bit)")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != DATASET_ID:
    fail("manifest must declare exactly one primary series")
if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total:
    fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {n}/{total}")

print(json.dumps({"verified_samples": n, "total_bytes": total, "total_values": total_vals,
                  "median_values": median, "above_65535_fraction": round(total_gt16 / total_vals, 4)}))
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
