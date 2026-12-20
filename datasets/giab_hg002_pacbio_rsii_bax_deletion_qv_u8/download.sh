#!/usr/bin/env bash
# Fetch only the byte ranges needed from the p0.1 bax.h5 part of 14 pinned
# GIAB HG002 PacBio RS II SMRT cells (P6-C4, NCBI SRA experiment SRX1033794,
# original-format submissions on the anonymous sra-pub-src-1 S3 bucket), plus
# each cell's small metadata.xml.
#
# The 1.7-5.9 GB part files are never downloaded whole. An iterative loop lets
# scripts/bax_plan.py walk the HDF5 metadata from a local sparse range cache
# and name the next missing byte ranges (64 KiB metadata blocks and
# attributes, then the ZMW tables, then the DeletionQV and MergeQV deflate
# chunks of the selected ZMWs, coalesced where contiguous); curl fetches them
# in parallel. Validation: metadata.xml size/sha256 pins and HG002 / P6-C4 /
# basecaller checks, HEAD Content-Length + ETag pins, superblock EOF == pinned
# size, in-file RunInfo BindingKit/SequencingKit/MovieName and basecaller
# ChangeListID checks, Phred QVDecoding attributes, exact range sizes, every
# selected chunk must inflate to 16384 uint8, and the selected value total,
# last selected hole, per-series chunk count and chunk-list sha256 must equal
# sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg002_pacbio_rsii_bax_deletion_qv_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
MAX_ROUNDS=40
MAX_STALLED=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

while IFS=$'\t' read -r run exp fname url size etag md5 movie murl msize msha nholes qvlen selvals lasthole \
    dcount dbytes dsha mcount mbytes msha2 <&3; do
  base="$DOWNLOAD_DIR/$run"
  store="$base/ranges"
  mkdir -p "$store"
  echo "[$(date -Is)] $run $fname size=$size"

  meta="$base/metadata.xml"
  if [[ ! -s "$meta" ]]; then
    curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 -o "$meta.part" "$murl"
    mv "$meta.part" "$meta"
  fi
  if ! python3 -I "$RECIPE_DIR/scripts/check_sources.py" metadata --xml "$meta" --size "$msize" --sha256 "$msha"; then
    rm -f "$meta"
    echo "metadata.xml validation failed for $run" >&2
    exit 1
  fi

  curl -fsSIL --retry 5 --retry-delay 5 --max-time 120 -D "$base/head.txt" -o /dev/null "$url"
  python3 -I "$RECIPE_DIR/scripts/check_sources.py" head --headers "$base/head.txt" --size "$size" --etag "$etag"

  done_ok=0
  stalled=0
  prev_bytes=-1
  for round in $(seq 1 "$MAX_ROUNDS"); do
    set +e
    python3 -I "$RECIPE_DIR/scripts/bax_plan.py" need --store "$store" --size "$size" --url "$url" \
      --config "$base/curl_round.cfg" --plan "$base/plan.json" --movie "$movie" \
      --selected_values "$selvals" --last_selected_hole "$lasthole" \
      --pin "deletion_qv_u8.chunk_count=$dcount" --pin "deletion_qv_u8.chunk_bytes=$dbytes" \
      --pin "deletion_qv_u8.chunk_list_sha256=$dsha" \
      --pin "merge_qv_u8.chunk_count=$mcount" --pin "merge_qv_u8.chunk_bytes=$mbytes" \
      --pin "merge_qv_u8.chunk_list_sha256=$msha2"
    rc=$?
    set -e
    if [[ $rc -eq 0 ]]; then
      done_ok=1
      break
    elif [[ $rc -ne 10 ]]; then
      echo "planner failed rc=$rc for $run" >&2
      exit 1
    fi
    set +e
    curl --parallel --parallel-max 8 -K "$base/curl_round.cfg"
    crc=$?
    set -e
    python3 -I "$RECIPE_DIR/scripts/bax_plan.py" commit --store "$store"
    have=$(du -sb "$store" | cut -f1)
    echo "  round $round curl_rc=$crc cached_bytes=$have"
    if [[ "$have" -le "$prev_bytes" ]]; then
      stalled=$((stalled + 1))
      if [[ $stalled -ge $MAX_STALLED ]]; then
        echo "no progress for $MAX_STALLED rounds on $run" >&2
        exit 1
      fi
      sleep $((10 * stalled))
    else
      stalled=0
    fi
    prev_bytes=$have
  done
  if [[ $done_ok -ne 1 ]]; then
    echo "exceeded $MAX_ROUNDS rounds for $run" >&2
    exit 1
  fi
  rm -f "$base/curl_round.cfg"
done 3< <(tail -n +2 "$SOURCES")

python3 -I - "$DOWNLOAD_DIR" "$SOURCES" <<'PY'
import csv, json, sys
from pathlib import Path
root, sources = Path(sys.argv[1]), sys.argv[2]
inv = []
with open(sources, newline="") as fh:
    for src in csv.DictReader(fh, delimiter="\t"):
        store = root / src["run_accession"] / "ranges"
        files = [p for p in store.iterdir() if p.name.endswith(".bin")]
        plan = json.loads((root / src["run_accession"] / "plan.json").read_text())
        inv.append({"run_accession": src["run_accession"], "range_files": len(files),
                    "cached_bytes": sum(p.stat().st_size for p in files),
                    "selected_zmws": len(plan["selected"]), "selected_values": plan["selected_values"],
                    "series": plan["series"]})
(root / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
print(f"download complete runs={len(inv)} cached_bytes={sum(i['cached_bytes'] for i in inv)} "
      f"selected_values={sum(i['selected_values'] for i in inv)}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
