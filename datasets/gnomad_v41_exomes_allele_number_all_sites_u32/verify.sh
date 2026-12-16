#!/usr/bin/env bash
# Independently re-derive every AN sample from the downloaded ranges (Python
# gzip multi-member stream + own line parser, not scripts/gnomad_an.py) and
# check the emitted samples, the index and the manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v41_exomes_allele_number_all_sites_u32"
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
AN_MAX = 2 * 730947
ROW = re.compile(rb"(chr[0-9XY]+):([0-9]+)\t([0-9]+)\t(?:true|false)\t(?:true|false)\t(?:true|false)\t(?:true|false)")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(c: dict) -> dict:
    rng = dl / "ranges" / f"{c['chrom']}_{c['range_start']}_{c['range_end']}.bgzf"
    raw = rng.read_bytes()
    if len(raw) != int(c["range_end"]) - int(c["range_start"]):
        fail(f"{rng.name}: wrong size")
    if c["sha256"] in ("", "-") or hashlib.sha256(raw).hexdigest() != c["sha256"]:
        fail(f"{rng.name}: sha256 does not match the chromosomes.tsv pin")
    del raw
    want = c["chrom"].encode()
    order = {c["prev_chrom"].encode(): 0, want: 1, c["next_chrom"].encode(): 2}
    vals = array.array("I")
    phase = -1
    seen_prev = seen_next = 0
    prev_pos = 0
    first_pos = last_pos = None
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
                ch = m.group(1)
                ph = order.get(ch)
                if ph is None or ph < phase:
                    fail(f"{rng.name}: unexpected chromosome order at {line[:40]!r}")
                phase = ph
                if ph == 0:
                    seen_prev += 1
                    continue
                if ph == 2:
                    seen_next += 1
                    continue
                if seen_prev == 0:
                    fail(f"{rng.name}: range does not start inside {c['prev_chrom']}")
                pos = int(m.group(2))
                an = int(m.group(3))
                if pos <= prev_pos:
                    fail(f"{rng.name}: locus {pos} not strictly increasing")
                if an % 2 or an > AN_MAX:
                    fail(f"{rng.name}: AN {an} odd or above {AN_MAX}")
                prev_pos = pos
                if first_pos is None:
                    first_pos = pos
                last_pos = pos
                vals.append(an)
    if seen_next == 0:
        fail(f"{rng.name}: {c['chrom']} is not followed by {c['next_chrom']}")
    if f"{c['chrom']}:{first_pos}" != c["first_locus"] or f"{c['chrom']}:{last_pos}" != c["last_locus"]:
        fail(f"{rng.name}: realized loci {first_pos}..{last_pos} differ from pins")
    if sys.byteorder != "little":
        vals.byteswap()
    expect = vals.tobytes()
    out = sample_dir / f"{c['chrom']}.u32"
    got = out.read_bytes()
    if got != expect:
        fail(f"{out.name}: bytes differ from independent re-derivation")
    n = len(vals)
    if c["rows"] in ("", "-") or n != int(c["rows"]):
        fail(f"{c['chrom']}: {n} rows does not match the chromosomes.tsv pin {c['rows']}")
    zeros = vals.count(0)
    return {"chrom": c["chrom"], "path": out.relative_to(data_root).as_posix(), "n": n,
            "bytes": len(got), "sha256": hashlib.sha256(got).hexdigest(),
            "zeros": zeros, "gt16": sum(1 for v in vals if v > 65535),
            "distinct": len(set(vals)), "min": min(vals), "max": max(vals),
            "first_pos": first_pos, "last_pos": last_pos}


lines = (recipe_dir / "chromosomes.tsv").read_text(encoding="ascii").splitlines()
head = lines[0].split("\t")
chroms = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
if [c["chrom"] for c in chroms] != [f"chr{i}" for i in range(8, 23)]:
    fail("chromosomes.tsv must list chr8..chr22")

rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows):
    fail("duplicate sample paths in index")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")

def safe_rederive(c: dict) -> dict:
    # SystemExit inside a Pool worker would kill it and hang pool.map;
    # convert it into an ordinary exception that propagates to the parent.
    try:
        return rederive(c)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None


with multiprocessing.get_context("fork").Pool(min(8, os.cpu_count() or 1)) as pool:
    results = pool.map(safe_rederive, chroms)

total_vals = total_zeros = total_gt16 = 0
report = []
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
    if (row["first_pos"], row["last_pos"]) != (res["first_pos"], res["last_pos"]):
        fail(f"{res['path']}: index loci mismatch")
    zf = res["zeros"] / res["n"]
    if res["n"] < 100000 or res["distinct"] < 1000 or zf >= 0.95 or res["max"] <= 65535:
        fail(f"{res['path']}: degenerate sample n={res['n']} distinct={res['distinct']} "
             f"zero_fraction={zf:.3f} max={res['max']}")
    total_vals += res["n"]
    total_zeros += res["zeros"]
    total_gt16 += res["gt16"]
    report.append({"chrom": res["chrom"], "values": res["n"], "zero_fraction": round(zf, 4),
                   "above_65535_fraction": round(res["gt16"] / res["n"], 4),
                   "distinct": res["distinct"], "max": res["max"]})

n = len(rows)
total = sum(r["sample_size_bytes"] for r in rows)
median = statistics.median(r["value_count"] for r in rows)
if n != 15 or total < 100 * 1024 or median < 1000 or total > 1_000_000_000:
    fail(f"floor/cap: samples={n} bytes={total} median={median}")
if total_gt16 / total_vals < 0.10:
    fail(f"only {total_gt16 / total_vals:.3f} of values exceed 65535 (hollow 32-bit)")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != DATASET_ID:
    fail("manifest must declare exactly one primary series")
if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total:
    fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {n}/{total}")

for r in report:
    print(json.dumps(r))
print(json.dumps({"verified_samples": n, "total_bytes": total, "total_values": total_vals,
                  "median_values": median, "zero_fraction": round(total_zeros / total_vals, 4),
                  "above_65535_fraction": round(total_gt16 / total_vals, 4)}))
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
