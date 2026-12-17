#!/usr/bin/env bash
# Fetch the 50 pinned NeuroVault collection 6618 (IBC) per-session Z maps
# listed in selection.tsv, plus the license page and API metadata records that
# validate them. Sequential, resumable, polite to neurovault.org.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="neurovault_ibc_single_subject_zmap_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MAP_DIR="$DOWNLOAD_DIR/maps"
REC_DIR="$DOWNLOAD_DIR/records"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
PY="$RECIPE_DIR/scripts/nv_zmap.py"
API="https://neurovault.org/api"
UA="openzl-public-datasets-neurovault-ibc/1.0"
EXPECTED_MAPS=50
EXPECTED_MAP_BYTES=152829169

mkdir -p "$MAP_DIR" "$REC_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  # small metadata objects: bounded time is fine here
  local url="$1" out="$2"
  rm -f "$out.part"
  curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 180 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# 1. license evidence (NeuroVault FAQ: all public data distributed under CC0)
fetch_small "https://neurovault.org/FAQ" "$DOWNLOAD_DIR/neurovault_faq.html"
python3 -I "$PY" check-license --faq "$DOWNLOAD_DIR/neurovault_faq.html"

# 2. collection record
fetch_small "$API/collections/6618/?format=json" "$DOWNLOAD_DIR/collection_6618.json"
python3 -I "$PY" check-collection --record "$DOWNLOAD_DIR/collection_6618.json"

# 3. per-image API record + map, sequentially
count=0
total=0
CHECKSUMS_TMP="$DOWNLOAD_DIR/checksums.tsv.tmp"
printf 'api_id\tfile_size\tsha256\n' > "$CHECKSUMS_TMP"
while IFS=$'\t' read -r api_id name subject task contrast file_size url; do
  [[ "$api_id" == "api_id" ]] && continue
  [[ -n "$api_id" ]] || continue
  rec="$REC_DIR/$api_id.json"
  if [[ ! -s "$rec" ]]; then
    fetch_small "$API/images/$api_id/?format=json" "$rec"
  fi
  python3 -I "$PY" check-record --selection "$SELECTION" --api-id "$api_id" --record "$rec"

  target="$MAP_DIR/$api_id.nii.gz"
  sha=""
  if [[ -f "$target" ]]; then
    if sha="$(python3 -I "$PY" check-nifti --gz "$target" --size "$file_size")"; then
      echo "validated existing $api_id ($name)"
    else
      echo "existing $target invalid; refetching"
      rm -f "$target"
      sha=""
    fi
  fi
  if [[ -z "$sha" ]]; then
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$file_size" ]]; then
      rm -f "$part"
    fi
    echo "fetch $api_id $name <- $url"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url"
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$file_size" ]]; then
      echo "size mismatch for $api_id: got $actual expected $file_size" >&2
      rm -f "$part"
      exit 1
    fi
    if ! sha="$(python3 -I "$PY" check-nifti --gz "$part" --size "$file_size")"; then
      echo "semantic validation failed for $api_id ($name); rejecting payload" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
    sleep 1
  fi
  printf '%s\t%s\t%s\n' "$api_id" "$file_size" "$sha" >> "$CHECKSUMS_TMP"
  count=$((count + 1))
  total=$((total + file_size))
done < "$SELECTION"

if [[ "$count" -ne "$EXPECTED_MAPS" || "$total" -ne "$EXPECTED_MAP_BYTES" ]]; then
  echo "selection realization mismatch: maps=$count bytes=$total" >&2
  exit 1
fi
mv "$CHECKSUMS_TMP" "$DOWNLOAD_DIR/checksums.tsv"
echo "[$(date -Is)] download done maps=$count bytes=$total"
