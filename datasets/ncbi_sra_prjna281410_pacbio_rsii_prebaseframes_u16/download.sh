#!/usr/bin/env bash
# Fetch only the byte ranges needed from the p0.1 bax.h5 part of each of the
# 8 pinned PacBio RS II SMRT cells (NCBI SRA SRR1980027..SRR1980034,
# experiment SRX997815, E. coli O104:H4 C227-11, 250 bp library, P5-C3).
#
# The 3.6-5.6 GB part files are never downloaded whole. Instead an iterative
# loop lets scripts/bax_plan.py walk the HDF5 metadata from a local sparse
# range cache and name the next missing byte ranges (64 KiB metadata blocks,
# then the ZMW tables, then the PreBaseFrames deflate chunks of the selected
# ZMWs, coalesced where contiguous); curl fetches them in parallel from the
# anonymous sra-pub-src-1 S3 bucket. Validation: efetch RUN->file mapping,
# HEAD Content-Length + ETag pins, superblock EOF == pinned size, exact range
# sizes, every selected chunk must inflate to 16384 uint16, and the selected
# value total, chunk count and chunk-list sha256 must equal sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_sra_prjna281410_pacbio_rsii_prebaseframes_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
MAX_ROUNDS=40
MAX_STALLED=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

RUNS="$(tail -n +2 "$SOURCES" | cut -f1 | paste -sd, -)"
EFETCH="$DOWNLOAD_DIR/efetch_runs.xml"
if [[ ! -s "$EFETCH" ]]; then
  echo "fetch efetch XML for $RUNS"
  curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -o "$EFETCH.part" \
    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=sra&id=$RUNS"
  mv "$EFETCH.part" "$EFETCH"
fi
if ! python3 -I "$RECIPE_DIR/scripts/check_sources.py" efetch --xml "$EFETCH" --sources "$SOURCES"; then
  rm -f "$EFETCH"
  echo "efetch validation failed" >&2
  exit 1
fi

while IFS=$'\t' read -r run exp fname url size etag md5 nholes pbflen selvals nchunks chbytes lasthole chsha <&3; do
  base="$DOWNLOAD_DIR/$run"
  store="$base/ranges"
  mkdir -p "$store"
  echo "[$(date -Is)] $run $fname size=$size"
  curl -fsSIL --retry 5 --retry-delay 5 --max-time 120 -D "$base/head.txt" -o /dev/null "$url"
  python3 -I "$RECIPE_DIR/scripts/check_sources.py" head --headers "$base/head.txt" --size "$size" --etag "$etag"

  done_ok=0
  stalled=0
  prev_bytes=-1
  for round in $(seq 1 "$MAX_ROUNDS"); do
    set +e
    python3 -I "$RECIPE_DIR/scripts/bax_plan.py" need --store "$store" --size "$size" --url "$url" \
      --config "$base/curl_round.cfg" --plan "$base/plan.json" \
      --chunk_list_sha256 "$chsha" --selected_values "$selvals" --chunk_count "$nchunks"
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
import csv, json, os, sys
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
                    "chunk_list_sha256": plan["chunk_list_sha256"]})
(root / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n")
print(f"download complete runs={len(inv)} cached_bytes={sum(i['cached_bytes'] for i in inv)} "
      f"selected_values={sum(i['selected_values'] for i in inv)}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
