#!/usr/bin/env bash
# Fetch the 50 pinned USDA FIA DataMart {ST}_TREE_GRM_COMPONENT.zip state
# tables listed in resources.tsv (50 US states; territories excluded, see
# README) and validate each one semantically.
#
# Pins: exact byte size (from HEAD, 2026-12-22) and, where already observed,
# sha256 ("-" = not yet observed; pin it from SHA256SUMS after the first
# validated download). The DataMart re-exports state tables when new
# inventory panels are loaded; if a pinned file has been refreshed upstream
# the script stops with a size/sha mismatch. Set FIA_ACCEPT_REFRESH=1 to
# accept the refreshed export (it is still fully validated) and then re-pin
# resources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usda_fia_tree_grm_component_annual_net_cuft_growth_f64"
BASE_URL="https://apps.fs.usda.gov/fia/datamart/CSV"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-fia-tree-grm/1.0 (numeric dataset collection)"
ACCEPT_REFRESH="${FIA_ACCEPT_REFRESH:-0}"

mkdir -p "$DOWNLOAD_DIR/inventory" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID accept_refresh=$ACCEPT_REFRESH"

sums_file="$DOWNLOAD_DIR/SHA256SUMS"
: > "$sums_file.part"
total=0
count=0
while IFS=$'\t' read -r state statecd size last_modified sha; do
  case "$state" in ''|'#'*) continue ;; esac
  name="${state}_TREE_GRM_COMPONENT.zip"
  url="$BASE_URL/$name"
  out="$DOWNLOAD_DIR/$name"
  have=""
  if [ -s "$out" ]; then have="$(wc -c < "$out" | tr -d ' ')"; fi
  if [ -n "$have" ] && { [ "$have" = "$size" ] || [ "$ACCEPT_REFRESH" = "1" ]; }; then
    echo "cache_hit $name bytes=$have"
  else
    rm -f "$out"
    if [ -s "$out.part" ]; then
      part_size="$(wc -c < "$out.part" | tr -d ' ')"
      if [ "$part_size" -gt "$size" ] || [ "$ACCEPT_REFRESH" = "1" ]; then rm -f "$out.part"; fi
    fi
    if [ -s "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" = "$size" ]; then
      echo "complete_partial $name"
    else
      echo "fetch $url expected_bytes=$size last_modified=\"$last_modified\""
      curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" "$url"
    fi
    mv "$out.part" "$out"
  fi
  actual="$(wc -c < "$out" | tr -d ' ')"
  got_sha="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$sha" = "-" ]; then sha=""; fi
  if [ "$actual" != "$size" ] || { [ -n "$sha" ] && [ "$got_sha" != "$sha" ]; }; then
    if [ "$ACCEPT_REFRESH" = "1" ]; then
      echo "WARN: upstream refresh accepted for $name: pinned size=$size sha=${sha:-none} got size=$actual sha=$got_sha"
    else
      echo "FATAL: pin mismatch for $name: expected size=$size sha=${sha:-none} got size=$actual sha=$got_sha (set FIA_ACCEPT_REFRESH=1 to accept a refreshed export)" >&2
      mv "$out" "$out.bad"
      exit 1
    fi
  fi
  python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$out" "$state" "$statecd" \
      "$DOWNLOAD_DIR/inventory/$state.json" || {
    echo "FATAL: semantic validation failed for $name" >&2
    mv "$out" "$out.bad"
    exit 1
  }
  printf '%s  %s\n' "$got_sha" "$name" >> "$sums_file.part"
  echo "ok $name bytes=$actual sha256=$got_sha pinned_sha=${sha:-none}"
  total=$((total + actual))
  count=$((count + 1))
done < "$RECIPE_DIR/resources.tsv"

if [ "$count" != 50 ]; then
  echo "FATAL: expected 50 state tables, validated $count" >&2
  exit 1
fi
mv "$sums_file.part" "$sums_file"
echo "validated_zips=$count total_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
