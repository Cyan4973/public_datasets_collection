#!/usr/bin/env bash
# Fetch the pinned CellMap ground-truth crops (labels/groundtruth/cropN/all/s0)
# from the public AWS Open Data bucket janelia-cosem-datasets (CC BY 4.0):
#   1. per crop: S3 ListObjectsV2 listing of all/s0/ (compared with the pinned
#      object count, byte total and listing SHA-256 in scripts/crops.tsv),
#      the crop .zattrs (class_names), all/.zattrs (multiscales) and
#      all/s0/.zarray;
#   2. per crop: the s0/.zattrs of each annotated atomic class (up to 47 of
#      the canonical 66 CellMap classes; their
#      complement_counts are the cross-check used by build and verify);
#   3. every zstd chunk object of all/s0, checked against its listed size and
#      S3 ETag (MD5 of the object; all objects are single-part).
# Only the selected crops are fetched; no per-class voxel arrays, no EM data.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="janelia_cellmap_fibsem_organelle_groundtruth_labels_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://janelia-cosem-datasets.s3.amazonaws.com"
UA="openzl-public-datasets-cellmap-download/1.0"
HELPER="$RECIPE_DIR/scripts/download_helper.py"
CROPS="$RECIPE_DIR/scripts/crops.tsv"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() { # url target
  curl --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# Step 1: listing + crop-level metadata (always refreshed; a few KB each).
while IFS=$'\t' read -r ds crop _rest; do
  [[ -z "$ds" || "$ds" == \#* ]] && continue
  base="$ds/$ds.zarr/recon-1/labels/groundtruth/$crop"
  dir="$DOWNLOAD_DIR/$ds/$crop"
  mkdir -p "$dir"
  small_get "$BUCKET/?list-type=2&prefix=$base/all/s0/" "$dir/listing.xml"
  small_get "$BUCKET/$base/.zattrs" "$dir/crop.zattrs"
  small_get "$BUCKET/$base/all/.zattrs" "$dir/all.zattrs"
  small_get "$BUCKET/$base/all/s0/.zarray" "$dir/s0.zarray"
  echo "metadata_ok dataset=$ds crop=$crop"
done < "$CROPS"

# Pins + semantics of the crop metadata (shape, dtype, compressor, 4 nm scale,
# class ontology) and of the listing (count, bytes, sha256, chunk keys).
python3 -I "$HELPER" check-meta --crops "$CROPS" --download-dir "$DOWNLOAD_DIR"

# Steps 2-3: per-class metadata and chunk objects, fetched in parallel from a
# curl config written by the helper; up to 4 rounds, each round only lists
# files that are missing or fail validation.
for round in 1 2 3 4; do
  cfg="$DOWNLOAD_DIR/curl_round.cfg"
  pending="$(python3 -I "$HELPER" plan --crops "$CROPS" --download-dir "$DOWNLOAD_DIR" --bucket "$BUCKET" --config "$cfg")"
  echo "round=$round pending_files=$pending"
  [[ "$pending" == 0 ]] && break
  curl --parallel --parallel-max 8 --globoff --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
    --create-dirs --user-agent "$UA" --config "$cfg" || echo "curl round $round reported errors; re-planning"
done
rm -f "$DOWNLOAD_DIR/curl_round.cfg"

# Final semantic validation: every chunk matches listed size and ETag MD5,
# decompresses with zstd to exactly 64^3 bytes, every class metadata file
# carries complement_counts for its class.
python3 -I "$HELPER" validate --crops "$CROPS" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
