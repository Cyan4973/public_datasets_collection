#!/usr/bin/env bash
# Download only the R1_DO_Torque column chunk (plus the parquet footer) of 45 pinned
# NREL Nevada Solar One Loads_20Hz daily parquet files from the public OEDI S3 data lake,
# using HTTP range requests. Whole daily files (140-220 MB each) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_oedi_nso_trough_drive_torque_f64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://oedi-data-lake.s3.amazonaws.com"
LISTING_URL="$BUCKET/?list-type=2&prefix=NSO/loads_20Hz/"
LICENSE_URL="https://catalog.data.gov/dataset/wind-and-structural-loads-on-parabolic-trough-solar-collectors-at-nevada-solar-one"
UA="openzl-public-datasets-nso-torque/1.0"
PY=(python3 -I -B "$RECIPE_DIR/scripts/download_check.py")

mkdir -p "$DL/meta" "$DL/tails" "$DL/chunks" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
rm -f "$DL/COMPLETE"

fetch_small() {  # url dest maxbytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

fetch_range() {  # url first last dest
  local url="$1" first="$2" last="$3" dest="$4" expect code got
  expect=$((last - first + 1))
  if [[ -f "$dest" && "$(stat -c %s "$dest")" == "$expect" ]]; then return 0; fi
  rm -f "$dest.part"
  # --max-filesize guards against a server that ignores Range and starts sending the whole file.
  code="$(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((expect + 65536)) --user-agent "$UA" \
    --range "$first-$last" --output "$dest.part" --write-out '%{http_code}' "$url")"
  got="$(stat -c %s "$dest.part")"
  if [[ "$code" != "206" || "$got" != "$expect" ]]; then
    echo "FATAL: range $first-$last of $url returned HTTP $code with $got bytes (expected 206, $expect)" >&2
    rm -f "$dest.part"; exit 1
  fi
  mv "$dest.part" "$dest"
}

# 1. License evidence (data.gov catalog entry for OEDI submission 5938, DOI 10.25984/2001061).
fetch_small "$LICENSE_URL" "$DL/meta/datagov_oedi_5938.html" 10000000
"${PY[@]}" license "$DL/meta/datagov_oedi_5938.html"

# 2. Object identity: every pinned key must still exist with the pinned size and ETag.
fetch_small "$LISTING_URL" "$DL/meta/s3_listing_loads_20Hz.xml" 5000000
"${PY[@]}" listing "$DL/meta/s3_listing_loads_20Hz.xml" "$RECIPE_DIR"

# 3. Per day: exact footer range, then the exact R1_DO_Torque column-chunk range, then decode-validate.
n=0
while IFS=$'\t' read -r -u 3 date key size _etag footer_len chunk_start chunk_len rest; do
  n=$((n + 1))
  if "${PY[@]}" quick "$DATA_ROOT" "$RECIPE_DIR" "$date"; then
    echo "[$(date -Is)] day $n $date already validated"
    continue
  fi
  url="$BUCKET/$key"
  fetch_range "$url" $((size - footer_len - 8)) $((size - 1)) "$DL/tails/$date.footer_tail"
  fetch_range "$url" "$chunk_start" $((chunk_start + chunk_len - 1)) "$DL/chunks/$date.R1_DO_Torque.chunk"
  if ! "${PY[@]}" day "$DATA_ROOT" "$RECIPE_DIR" "$date"; then
    echo "FATAL: $date failed validation; removing its files so a rerun refetches them" >&2
    rm -f "$DL/tails/$date.footer_tail" "$DL/chunks/$date.R1_DO_Torque.chunk" "$DL/chunks/$date.ok.json"
    exit 1
  fi
done 3< <(grep -v '^#' "$RECIPE_DIR/days.tsv" | tail -n +2)

[[ "$n" == "45" ]] || { echo "FATAL: expected 45 pinned days, processed $n" >&2; exit 1; }
"${PY[@]}" summary "$DATA_ROOT" "$RECIPE_DIR"
date -Is > "$DL/COMPLETE"
echo "[$(date -Is)] download done: $(du -sb "$DL" | cut -f1) bytes under $DL"
