#!/usr/bin/env bash
# Fetch the published COSEM endoplasmic-reticulum network prediction arrays
# (N5 labels/er_pred, multiscale level s4) of the 7 pinned Janelia cultured-
# cell FIB-SEM volumes from the public AWS Open Data bucket
# janelia-cosem-datasets (CC BY 4.0):
#   1. the AWS Open Data registry YAML (license evidence; must state
#      CC-BY-4.0 for arn:aws:s3:::janelia-cosem-datasets);
#   2. per volume: s4/attributes.json and every page of the S3 ListObjectsV2
#      listing of s4/ (continuation tokens followed), compared with the pinned
#      grid size, listed block count, byte total and listing SHA-256 in
#      scripts/volumes.tsv;
#   3. every listed gzip N5 block object (1 GET per block, 1,916 blocks,
#      85,021,057 bytes), checked against its listed size and S3 ETag (MD5,
#      all objects are single-part), its N5 header and its gzip payload size.
# Only listed blocks are requested, so an HTTP error on any block is a
# failure. Blocks absent from the listing (jrc_hela-bfa 37, jrc_cos7-11 421)
# are N5 fill 0 and are never requested. Per-block files make reruns resume:
# each round only lists blocks that are missing or fail their size/MD5 check.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="openorganelle_cosem_er_cnn_prediction_volume_s4_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://janelia-cosem-datasets.s3.amazonaws.com"
REGISTRY_YAML="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/janelia-cosem.yaml"
UA="openzl-public-datasets-cosem-download/1.0"
HELPER="$RECIPE_DIR/scripts/download_helper.py"
VOLUMES="$RECIPE_DIR/scripts/volumes.tsv"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() { # url target [extra curl args...]
  local url="$1" target="$2"
  shift 2
  curl --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$target.part" "$@" "$url"
  mv "$target.part" "$target"
}

# Step 1: license evidence.
small_get "$REGISTRY_YAML" "$DOWNLOAD_DIR/janelia-cosem.yaml"
grep -q '^License: CC-BY-4.0' "$DOWNLOAD_DIR/janelia-cosem.yaml" \
  || { echo "ERROR: registry YAML no longer states License: CC-BY-4.0"; exit 1; }
grep -q 'arn:aws:s3:::janelia-cosem-datasets' "$DOWNLOAD_DIR/janelia-cosem.yaml" \
  || { echo "ERROR: registry YAML no longer lists arn:aws:s3:::janelia-cosem-datasets"; exit 1; }
grep -q 'Raw FIB-SEM datasets and derived data' "$DOWNLOAD_DIR/janelia-cosem.yaml" \
  || { echo "ERROR: registry YAML no longer describes the bucket as raw datasets and derived data"; exit 1; }
echo "license_ok CC-BY-4.0 arn:aws:s3:::janelia-cosem-datasets (raw datasets and derived data)"

# Step 2: per-volume metadata and paginated listing (always refreshed; KBs).
while IFS=$'\t' read -r ds _rest; do
  [[ -z "$ds" || "$ds" == \#* ]] && continue
  s4="$ds/$ds.n5/labels/er_pred/s4"
  mkdir -p "$DOWNLOAD_DIR/$ds"
  small_get "$BUCKET/$s4/attributes.json" "$DOWNLOAD_DIR/$ds/attributes.json"
  rm -f "$DOWNLOAD_DIR/$ds"/listing.*.xml
  page=0
  cont=""
  while :; do
    args=(--get --data-urlencode "list-type=2" --data-urlencode "max-keys=1000" --data-urlencode "prefix=$s4/")
    [[ -n "$cont" ]] && args+=(--data-urlencode "continuation-token=$cont")
    small_get "$BUCKET/" "$DOWNLOAD_DIR/$ds/listing.$page.xml" "${args[@]}"
    cont="$(python3 -I "$HELPER" next-token --page "$DOWNLOAD_DIR/$ds/listing.$page.xml")"
    page=$((page + 1))
    [[ -z "$cont" ]] && break
    [[ "$page" -ge 50 ]] && { echo "ERROR: $ds listing exceeds 50 pages"; exit 1; }
  done
  echo "metadata_fetched dataset=$ds listing_pages=$page"
done < "$VOLUMES"

python3 -I "$HELPER" check-meta --volumes "$VOLUMES" --download-dir "$DOWNLOAD_DIR"

# Step 3: block objects, fetched in parallel from a curl config written by the
# helper; up to 5 rounds, each round only lists blocks still missing/invalid.
for round in 1 2 3 4 5; do
  cfg="$DOWNLOAD_DIR/curl_round.cfg"
  pending="$(python3 -I "$HELPER" plan --volumes "$VOLUMES" --download-dir "$DOWNLOAD_DIR" --bucket "$BUCKET" --config "$cfg")"
  echo "[$(date -Is)] round=$round pending_blocks=$pending"
  [[ "$pending" == 0 ]] && break
  curl --parallel --parallel-max 8 --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --speed-limit 1024 --speed-time 60 --max-time 900 \
    --create-dirs --user-agent "$UA" --config "$cfg" || echo "curl round $round reported errors; re-planning"
done
rm -f "$DOWNLOAD_DIR/curl_round.cfg"

# Final semantic validation of every block (size, ETag MD5, N5 header, gzip).
python3 -I "$HELPER" validate --volumes "$VOLUMES" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
