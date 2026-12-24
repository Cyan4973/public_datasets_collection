#!/usr/bin/env bash
# Build raw little-endian uint32 samples of PGGB pangenome-graph path walks: one sample per
# embedded assembly-contig path (one GFA v1.0 'P' line), holding the node id of every step in
# stored order with the +/- orientation dropped. Scope: chr19-chr22 graphs (both reference
# paths + every K-th haplotype P line in stored order, one K for all four autosomes) and the
# chrY graph (every path). Paths under 1,000 steps are dropped whole. Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_pggb_v1_chrom_gfa_path_node_id_walk_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import csv
import hashlib
import json
import os
import re
import shutil
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import gfa_paths as g

DATASET_ID = "hprc_pggb_v1_chrom_gfa_path_node_id_walk_u32"
SERIES_ID = "pggb_path_step_node_id_u32"
AUTOSOMES = ("chr19", "chr20", "chr21", "chr22")
CHROMS = AUTOSOMES + ("chrY",)
MIN_STEPS = 1000
AUTOSOME_BUDGET_VALUES = 75_000_000   # 300 MB of uint32 across chr19-chr22
MAX_PRIMARY_BYTES = 1_000_000_000

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
sample_dir = root / "samples" / DATASET_ID / SERIES_ID
index_dir = root / "index" / DATASET_ID
filter_dir = root / "filtered" / DATASET_ID
pins = list(csv.DictReader(open(Path(os.environ["SCRIPTS"]) / "files.tsv", encoding="utf-8"), delimiter="\t"))
for name in ("inventory.tsv", "paths.tsv"):
    if not (download_dir / name).is_file():
        raise SystemExit(f"missing {download_dir / name}; run download.sh first")
inventory = list(csv.DictReader(open(download_dir / "inventory.tsv", encoding="utf-8"), delimiter="\t"))
if [(r["chrom"], r["key"], r["etag"]) for r in inventory] != [(r["chrom"], r["key"], r["etag"]) for r in pins]:
    raise SystemExit("inventory.tsv does not match scripts/files.tsv")
if tuple(r["chrom"] for r in inventory) != CHROMS:
    raise SystemExit("unexpected chromosome list")

paths = []
for r in csv.DictReader(open(download_dir / "paths.tsv", encoding="utf-8"), delimiter="\t"):
    paths.append({"chrom": r["chrom"], "p_ordinal": int(r["p_ordinal"]), "name": r["name"],
                  "steps": int(r["steps"]), "is_reference": r["is_reference"] == "1",
                  "hap_ordinal": None if r["hap_ordinal"] == "" else int(r["hap_ordinal"])})

# Stride: fixed from stored order and step counts only (never from node-id values).
K, auto_values = g.choose_stride(paths, AUTOSOMES, AUTOSOME_BUDGET_VALUES, MIN_STEPS)
keep = {(p["chrom"], p["p_ordinal"]): p for p in paths if g.selected(p, K, AUTOSOMES, MIN_STEPS)}
print(f"stride K={K} autosome_values={auto_values} selected_paths={len(keep)}")

if sample_dir.parent.exists():
    shutil.rmtree(sample_dir.parent)
sample_dir.mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)

rows, per_chrom = [], []
total_bytes = 0
for inv in inventory:
    chrom = inv["chrom"]
    path = download_dir / inv["local_file"]
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 24), b""):
            h.update(chunk)
    if h.hexdigest() != inv["sha256"]:
        raise SystemExit(f"{path.name}: sha256 differs from inventory.tsv")
    t0 = time.time()
    chrom_rows = []

    def on_path(i, name, steps):
        global total_bytes
        p = keep.get((chrom, i))
        if p is None:
            return
        if p["name"] != name:
            raise SystemExit(f"{chrom} P#{i}: name {name} != inventory {p['name']}")
        ids, n_rev = g.parse_steps(steps)
        if len(ids) != p["steps"]:
            raise SystemExit(f"{chrom} {name}: {len(ids)} steps != inventory {p['steps']}")
        lo, hi = min(ids), max(ids)
        if lo == hi:
            raise SystemExit(f"{chrom} {name}: constant walk")
        if sys.byteorder != "little":
            ids.byteswap()
        data = ids.tobytes()
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", name)
        out = sample_dir / f"{chrom}_p{i:05d}_{safe}.bin"
        out.write_bytes(data)
        total_bytes += len(data)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit(f"primary output exceeds cap: {total_bytes}")
        chrom_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": out.relative_to(root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(ids),
            "sample_geometry": "graph_path_step_sequence_1d",
            "sample_rank": 1,
            "sample_axes": ["path_step"],
            "natural_record_kind": "gfa_p_line_assembly_contig_path",
            "chrom_graph": chrom,
            "path_name": name,
            "p_ordinal": i,
            "hap_ordinal": p["hap_ordinal"],
            "is_reference": p["is_reference"],
            "reverse_steps": n_rev,
            "min": lo,
            "max": hi,
            "sha256": hashlib.sha256(data).hexdigest(),
        })

    counts = g.scan(path, on_path)
    if counts["S"] != int(inv["s_count"]) or counts["P"] != int(inv["p_count"]):
        raise SystemExit(f"{chrom}: counts differ from inventory")
    for r in chrom_rows:
        if r["max"] > counts["S"]:
            raise SystemExit(f"{chrom} {r['path_name']}: node id {r['max']} > S count {counts['S']}")
        r["graph_node_count"] = counts["S"]
    want = sum(1 for k in keep if k[0] == chrom)
    if len(chrom_rows) != want:
        raise SystemExit(f"{chrom}: wrote {len(chrom_rows)} samples, expected {want}")
    cp = [p for p in paths if p["chrom"] == chrom]
    per_chrom.append({
        "chrom": chrom, "graph_node_count": counts["S"], "p_lines": counts["P"],
        "steps_total": sum(p["steps"] for p in cp),
        "paths_ge_1000_steps": sum(1 for p in cp if p["steps"] >= MIN_STEPS),
        "paths_kept": len(chrom_rows), "steps_kept": sum(r["value_count"] for r in chrom_rows),
        "reference_paths_kept": [r["path_name"] for r in chrom_rows if r["is_reference"]],
    })
    rows.extend(chrom_rows)
    print(f"{chrom}: S={counts['S']} P={counts['P']} kept={len(chrom_rows)} "
          f"values={sum(r['value_count'] for r in chrom_rows)} secs={time.time() - t0:.0f}")

lengths = [r["value_count"] for r in rows]
if len(rows) < 50 or statistics.median(lengths) < 1000:
    raise SystemExit(f"too few or too small samples: {len(rows)}")
q = statistics.quantiles(lengths, n=20)
stats = {
    "dataset_id": DATASET_ID, "series_id": SERIES_ID,
    "stride_K": K, "autosome_budget_values": AUTOSOME_BUDGET_VALUES, "min_steps": MIN_STEPS,
    "samples": len(rows), "values": sum(lengths), "primary_bytes": total_bytes,
    "reverse_steps": sum(r["reverse_steps"] for r in rows),
    "length_min": min(lengths), "length_p05": q[0], "length_median": statistics.median(lengths),
    "length_p95": q[18], "length_max": max(lengths),
    "per_chrom": per_chrom,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for row in rows:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
print(json.dumps({k: v for k, v in stats.items() if k != "per_chrom"}, indent=1))
print(f"series {SERIES_ID}: sample_count={len(rows)} total_size_bytes={total_bytes}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
