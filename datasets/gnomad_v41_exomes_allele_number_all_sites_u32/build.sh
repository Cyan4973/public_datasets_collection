#!/usr/bin/env bash
# Decode the downloaded whole-chromosome BGZF ranges (chr8..chr22) and emit one
# uint32 little-endian AN vector per chromosome, rows in file (coordinate) order.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v41_exomes_allele_number_all_sites_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import shutil
import statistics
import sys
import multiprocessing
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import gnomad_an as G  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = DATASET_ID
MAX_PRIMARY_BYTES = 1_000_000_000
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

lines = (recipe_dir / "chromosomes.tsv").read_text(encoding="ascii").splitlines()
head = lines[0].split("\t")
chroms = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
if [c["chrom"] for c in chroms] != [f"chr{i}" for i in range(8, 23)]:
    raise SystemExit("chromosomes.tsv must list chr8..chr22 in order")

G.check_header(str(dl / "header_block_0_83.bgzf"))

for d in (out_dir, index_dir, filt_dir):
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)


def job(c: dict) -> dict:
    rng = dl / "ranges" / f"{c['chrom']}_{c['range_start']}_{c['range_end']}.bgzf"
    if rng.stat().st_size != int(c["range_end"]) - int(c["range_start"]):
        raise SystemExit(f"{rng.name}: wrong size")
    out = out_dir / f"{c['chrom']}.u32"
    st = G.parse_range(str(rng), c["chrom"], c["prev_chrom"], c["next_chrom"],
                       c["first_locus"], c["last_locus"], str(out))
    if c["rows"] != "-" and st["rows"] != int(c["rows"]):
        raise SystemExit(f"{c['chrom']}: {st['rows']} rows != pinned {c['rows']}")
    st["sha256"] = hashlib.sha256(out.read_bytes()).hexdigest()
    st["range"] = rng.name
    return st

def safe_job(c: dict) -> dict:
    # SystemExit inside a Pool worker would kill it and hang pool.map;
    # convert it into an ordinary exception that propagates to the parent.
    try:
        return job(c)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None


with multiprocessing.get_context("fork").Pool(min(8, os.cpu_count() or 1)) as pool:
    stats = pool.map(safe_job, chroms)

rows = []
total = 0
for st in stats:
    path = out_dir / f"{st['chrom']}.u32"
    size = path.stat().st_size
    if size != 4 * st["rows"]:
        raise SystemExit(f"{path.name}: size {size} != 4 * {st['rows']}")
    total += size
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": size,
        "value_count": st["rows"],
        "natural_record_kind": "chromosome_allele_number_track",
        "sample_geometry": "per_site_vector_in_coordinate_order",
        "sample_rank": 1,
        "sample_axes": ["listed_site"],
        "chrom": st["chrom"],
        "first_pos": st["first_pos"],
        "last_pos": st["last_pos"],
        "min": st["min"],
        "max": st["max"],
        "zero_fraction": st["zero_fraction"],
        "above_65535_fraction": st["above_65535_fraction"],
        "distinct_values": st["distinct_values"],
        "sha256": st["sha256"],
    })
    print(f"{st['chrom']}: rows={st['rows']} pos={st['first_pos']}-{st['last_pos']} "
          f"zero_frac={st['zero_fraction']} gt65535_frac={st['above_65535_fraction']} "
          f"max={st['max']} distinct={st['distinct_values']}")

with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

n_vals = sum(r["value_count"] for r in rows)
agg = hashlib.sha256()
for r in rows:
    agg.update(bytes.fromhex(r["sha256"]))
summary = {
    "dataset_id": DATASET_ID,
    "sample_count": len(rows),
    "total_size_bytes": total,
    "value_count": n_vals,
    "median_sample_values": statistics.median(r["value_count"] for r in rows),
    "zero_fraction_overall": round(sum(s["zeros"] for s in stats) / n_vals, 6),
    "above_65535_fraction_overall": round(sum(s["above_65535"] for s in stats) / n_vals, 6),
    "max_zero_fraction": max(r["zero_fraction"] for r in rows),
    "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    "chromosomes": stats,
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(json.dumps({k: v for k, v in summary.items() if k != "chromosomes"}, indent=1))
PY
echo "[$(date -Is)] build done dataset=$DATASET_ID"
