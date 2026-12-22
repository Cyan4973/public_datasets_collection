#!/usr/bin/env bash
# Documentation only: regenerate pinned_series.tsv from the live NBIA listing
# (~113 KB). download.sh does not call this. Output goes to
# $DATA_DIR/discovery/<id>/ and is compared with the committed pin file.
# DICOM sha256 values come from probe_dicom_sha256.tsv (observed from fetched
# getImage ZIPs) and, after a full download, from
# $DATA_DIR/downloads/<id>/dicom_sha256.tsv when present.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64"
DISCOVERY_DIR="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DISCOVERY_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1

listing="$DISCOVERY_DIR/series_rtstruct.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 300 --max-filesize 20000000 --output "$listing.part" \
  "https://services.cancerimagingarchive.net/nbia-api/services/v1/getSeries?Collection=Pancreatic-CT-CBCT-SEG&Modality=RTSTRUCT"
mv "$listing.part" "$listing"
known="$RECIPE_DIR/probe_dicom_sha256.tsv"
observed="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID/dicom_sha256.tsv"
if [ -s "$observed" ]; then
  known="$observed"
fi
python3 "$RECIPE_DIR/discover.py" --listing "$listing" --known-sha "$known" --out "$DISCOVERY_DIR/pinned_series.tsv"
if cmp -s "$DISCOVERY_DIR/pinned_series.tsv" "$RECIPE_DIR/pinned_series.tsv"; then
  echo "discovery reproduces the committed pin file"
else
  echo "discovery differs from the committed pin file" >&2
  exit 1
fi
