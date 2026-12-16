#!/usr/bin/env bash
# Decode the local gnomAD v2.1 exomes coverage summary (BGZF TSV) and emit,
# per autosome 1..22, the 'median' column as one uint8 vector in file
# (coordinate) order, plus an auxiliary uint32 run table (start_pos, length)
# that restores the GRCh37 positions. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v21_exomes_coverage_median_depth_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import math
import os
import shutil
import statistics
import sys
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import gnomad_cov as G  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
PRIMARY = "gnomad_v21_exomes_coverage_median_depth_u8"
AUX = "gnomad_v21_exomes_coverage_contig_runs_u32"
OBJECT_BYTES = 1688344712
MAX_PRIMARY_BYTES = 1_000_000_000
data_root = Path(os.environ["DATA_ROOT"])
src = data_root / "downloads" / DATASET_ID / "gnomad.exomes.coverage.summary.tsv.bgz"
out_p = data_root / "samples" / DATASET_ID / PRIMARY
out_a = data_root / "samples" / DATASET_ID / AUX
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

if not src.is_file() or src.stat().st_size != OBJECT_BYTES:
    raise SystemExit(f"missing or wrong-size source {src}; run download.sh first")

for d in (out_p, out_a, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)

try:
    col = G.build_tracks(str(src))
except G.FormatError as e:
    raise SystemExit(f"FATAL: {e}")


def entropy(hist: collections.Counter, n: int) -> float:
    return -sum(c / n * math.log2(c / n) for c in hist.values() if c)


rows = []
stats = []
total_p = 0
for chrom in G.AUTOSOMES:
    tr = col.tracks[chrom]
    vals = bytes(tr.values)
    n = len(vals)
    if n < 1000:
        raise SystemExit(f"chrom {chrom}: only {n} rows")
    if sum(tr.runs[1::2]) != n:
        raise SystemExit(f"chrom {chrom}: run lengths do not sum to row count")
    hist = collections.Counter(vals)
    pth = out_p / f"chr{chrom}.u8"
    pth.write_bytes(vals)
    ath = out_a / f"chr{chrom}.u32"
    runs = tr.runs
    if sys.byteorder != "little":
        runs = type(runs)(runs)
        runs.byteswap()
    ath.write_bytes(runs.tobytes())
    total_p += n
    if total_p > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    st = {
        "chrom": chrom,
        "rows": n,
        "first_pos": tr.first_pos,
        "last_pos": tr.last_pos,
        "contig_runs": len(tr.runs) // 2,
        "min": min(vals),
        "max": max(vals),
        "distinct_values": len(hist),
        "zero_fraction": round(hist[0] / n, 6),
        "cap100_fraction": round(hist[100] / n, 6),
        "mode_fraction": round(max(hist.values()) / n, 6),
        "entropy_bits": round(entropy(hist, n), 4),
        "mean_value": round(sum(k * c for k, c in hist.items()) / n, 4),
        "sha256": hashlib.sha256(vals).hexdigest(),
        "aux_sha256": hashlib.sha256(ath.read_bytes()).hexdigest(),
    }
    stats.append(st)
    common = {
        "dataset_id": DATASET_ID,
        "endianness": "little",
        "chrom": f"chr{chrom}",
        "assembly": "GRCh37",
    }
    rows.append({
        **common,
        "series_id": PRIMARY,
        "role": "primary",
        "sample_path": pth.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 8,
        "element_size_bytes": 1,
        "sample_size_bytes": n,
        "value_count": n,
        "natural_record_kind": "chromosome_median_coverage_track",
        "sample_geometry": "per_covered_base_vector_in_coordinate_order",
        "sample_rank": 1,
        "sample_axes": ["covered_base"],
        "first_pos": tr.first_pos,
        "last_pos": tr.last_pos,
        "min": st["min"],
        "max": st["max"],
        "distinct_values": st["distinct_values"],
        "zero_fraction": st["zero_fraction"],
        "cap100_fraction": st["cap100_fraction"],
        "sha256": st["sha256"],
    })
    rows.append({
        **common,
        "series_id": AUX,
        "role": "auxiliary",
        "sample_path": ath.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 32,
        "element_size_bytes": 4,
        "sample_size_bytes": 4 * len(tr.runs),
        "value_count": len(tr.runs),
        "natural_record_kind": "chromosome_contiguous_run_table",
        "sample_geometry": "interleaved_start_pos_run_length_pairs",
        "sample_rank": 2,
        "sample_axes": ["run", "start_pos_or_length"],
        "sha256": st["aux_sha256"],
    })
    print(f"chr{chrom}: rows={n} pos={tr.first_pos}-{tr.last_pos} runs={st['contig_runs']} "
          f"min={st['min']} max={st['max']} zero={st['zero_fraction']} cap100={st['cap100_fraction']} "
          f"H0={st['entropy_bits']} mean={st['mean_value']}")

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

agg = hashlib.sha256()
for st in stats:
    agg.update(bytes.fromhex(st["sha256"]))
summary = {
    "dataset_id": DATASET_ID,
    "primary_sample_count": len(stats),
    "primary_total_size_bytes": total_p,
    "primary_value_count": total_p,
    "median_sample_values": statistics.median(s["rows"] for s in stats),
    "aux_total_size_bytes": sum(r["sample_size_bytes"] for r in rows if r["role"] == "auxiliary"),
    "excluded_rows": col.other_rows,
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    "chromosomes": stats,
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: v for k, v in summary.items() if k != "chromosomes"}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
