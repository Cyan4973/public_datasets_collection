#!/usr/bin/env bash
# Download the pinned AEMO MMSDM monthly DISPATCHLOAD zips (2025-12 .. 2026-11).
# Resources, parts, sizes and URLs are pinned in scripts/resources.tsv (resolved by discover.sh).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="aemo_nem_dispatchload_unit_totalcleared_mw_f32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-aemo-dispatchload/1.0"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness check on the first pinned file (one-byte range GET).
first_url="$(awk -F'\t' '!/^#/ {print $6; exit}' "$RECIPE_DIR/scripts/resources.tsv")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"

n=0
total=0
# Tab is an IFS whitespace char (empty sha256 fields would collapse), so map tabs to '|'.
while IFS='|' read -r month part name size sha url; do
  case "$month" in ''|'#'*) continue ;; esac
  local_name="${name//\#/_}"
  dest="$DOWNLOAD_DIR/$local_name"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit month=$month part=$part file=$local_name"
  else
    rm -f "$dest"
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -gt "$size" ]; then rm -f "$dest.part"; fi
    if [ ! -f "$dest.part" ] || [ "$(stat -c %s "$dest.part")" != "$size" ]; then
      echo "fetch month=$month part=$part size=$size"
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$dest.part" "$url"
    fi
    actual="$(stat -c %s "$dest.part")"
    if [ "$actual" != "$size" ]; then
      echo "FATAL: $name size $actual != pinned $size (upstream changed?)" >&2
      rm -f "$dest.part"
      exit 1
    fi
    if ! python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$dest.part" "$name" "$month"; then
      echo "FATAL: $name failed semantic validation" >&2
      mv "$dest.part" "$dest.invalid"
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  if [ -n "$sha" ]; then
    printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status || {
      echo "FATAL: sha256 mismatch for $name" >&2
      exit 1
    }
  fi
  n=$((n + 1))
  total=$((total + size))
done < <(tr '\t' '|' < "$RECIPE_DIR/scripts/resources.tsv")

( cd "$DOWNLOAD_DIR" && sha256sum -- *.zip > SHA256SUMS )
echo "files=$n bytes=$total sha256s=$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
