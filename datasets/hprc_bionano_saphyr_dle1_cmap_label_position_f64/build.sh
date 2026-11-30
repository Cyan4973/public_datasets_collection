#!/usr/bin/env bash
# Build raw little-endian float64 samples of Bionano DLE-1 label positions:
# one sample per de novo consensus genome map (CMapId) with NumSites >= 1000,
# from the 30 pinned HPRC Saphyr DLE-1 CMAP 0.2 files. Each sample holds the
# 'Position' column (bp) of the map's LabelChannel==1 rows in file order; the
# LabelChannel==0 end-of-map sentinel row (Position == ContigLength) is dropped.
# Local files only.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_bionano_saphyr_dle1_cmap_label_position_f64"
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
import shutil
import statistics
import sys
from array import array
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import cmap

DATASET_ID = "hprc_bionano_saphyr_dle1_cmap_label_position_f64"
SERIES_ID = "dle1_consensus_map_label_position_f64"
MIN_LABELS = 1000
EXPECTED_FILES = 30
MAX_PRIMARY_BYTES = 1_000_000_000

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
sample_dir = root / "samples" / DATASET_ID / SERIES_ID
index_dir = root / "index" / DATASET_ID
filter_dir = root / "filtered" / DATASET_ID
pins = list(csv.DictReader(open(Path(os.environ["SCRIPTS"]) / "cmaps.tsv", encoding="utf-8"), delimiter="\t"))
inv_path = download_dir / "inventory.tsv"
if not inv_path.is_file():
    raise SystemExit(f"missing {inv_path}; run download.sh first")
inventory = list(csv.DictReader(open(inv_path, encoding="utf-8"), delimiter="\t"))
if [(r["ordinal"], r["key"], r["etag"]) for r in inventory] != [(r["ordinal"], r["key"], r["etag"]) for r in pins]:
    raise SystemExit("inventory.tsv does not match scripts/cmaps.tsv")
if len(inventory) != EXPECTED_FILES:
    raise SystemExit(f"{len(inventory)} files, expected {EXPECTED_FILES}")

if sample_dir.parent.exists():
    shutil.rmtree(sample_dir.parent)
sample_dir.mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filter_dir.mkdir(parents=True, exist_ok=True)

rows = []
per_file = []
total_bytes = 0
lengths = []
for inv in inventory:
    path = download_dir / inv["local_file"]
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 24), b""):
            h.update(chunk)
    if h.hexdigest() != inv["sha256"]:
        raise SystemExit(f"{path.name}: sha256 differs from inventory.tsv")
    it = cmap.iter_maps(path)
    info, _ = next(it)
    n_maps = n_kept = labels_all = labels_kept = 0
    for ordinal_in_file, (_, m) in enumerate(it, 1):
        n_maps += 1
        labels_all += m["num_sites"]
        if m["num_sites"] < MIN_LABELS:
            continue
        vals = array("d", m["positions"])
        if len(vals) != m["num_sites"]:
            raise SystemExit("label count mismatch")
        if min(vals) == max(vals):
            raise SystemExit(f"{inv['sample']} map {m['cmap_id']}: constant positions")
        if sys.byteorder != "little":
            vals.byteswap()
        data = vals.tobytes()
        out = sample_dir / f"{inv['ordinal']}_{inv['sample']}_cmap{m['cmap_id']:05d}.bin"
        out.write_bytes(data)
        total_bytes += len(data)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit(f"primary output exceeds cap: {total_bytes}")
        n_kept += 1
        labels_kept += len(vals)
        lengths.append(len(vals))
        ties = sum(1 for a, b in zip(m["positions"], m["positions"][1:]) if a == b)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "role": "primary",
            "sample_path": out.relative_to(root).as_posix(),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "sample_geometry": "consensus_map_label_sequence_1d",
            "sample_rank": 1,
            "sample_axes": ["label_site"],
            "natural_record_kind": "bionano_de_novo_consensus_genome_map",
            "source_file_ordinal": int(inv["ordinal"]),
            "hprc_sample": inv["sample"],
            "source_key": inv["key"],
            "cmap_id": m["cmap_id"],
            "map_ordinal_in_file": ordinal_in_file,
            "contig_length_bp": m["contig_length"],
            "num_sites": m["num_sites"],
            "equal_adjacent_positions": ties,
            # float64 is the stored dtype and the parsed Python float, so these are the stored min/max
            "min": min(m["positions"]),
            "max": max(m["positions"]),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    per_file.append({"ordinal": inv["ordinal"], "sample": inv["sample"], "maps": n_maps, "maps_kept": n_kept,
                     "maps_dropped_below_1000_labels": n_maps - n_kept, "labels": labels_all,
                     "labels_kept": labels_kept, "hostname": info["hostname"]})
    print(f"file {inv['ordinal']} {inv['sample']}: maps={n_maps} kept={n_kept} labels={labels_all} kept_labels={labels_kept}")

if len(lengths) < EXPECTED_FILES or statistics.median(lengths) < 1000:
    raise SystemExit(f"too few or too small samples: {len(lengths)}")
labels_all = sum(f["labels"] for f in per_file)
labels_kept = sum(f["labels_kept"] for f in per_file)
q = statistics.quantiles(lengths, n=20)
stats = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "files": len(per_file),
    "min_labels_per_map": MIN_LABELS,
    "maps_total": sum(f["maps"] for f in per_file),
    "maps_kept": len(lengths),
    "maps_dropped_below_1000_labels": sum(f["maps_dropped_below_1000_labels"] for f in per_file),
    "labels_total": labels_all,
    "labels_kept": labels_kept,
    "labels_kept_fraction": round(labels_kept / labels_all, 6),
    "end_of_map_sentinel_rows_dropped": sum(f["maps"] for f in per_file),
    "samples_per_file_min": min(f["maps_kept"] for f in per_file),
    "samples_per_file_max": max(f["maps_kept"] for f in per_file),
    "length_min": min(lengths), "length_p05": q[0], "length_median": statistics.median(lengths),
    "length_p95": q[18], "length_max": max(lengths),
    "equal_adjacent_positions_total": sum(r["equal_adjacent_positions"] for r in rows),
    "primary_bytes": total_bytes,
    "per_file": per_file,
}
(filter_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
    for row in rows:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
print(json.dumps({k: v for k, v in stats.items() if k != "per_file"}, indent=1))
print(f"series {SERIES_ID}: sample_count={len(rows)} total_size_bytes={total_bytes}")
PY

echo "[$(date -Is)] build done dataset=$DATASET_ID"
