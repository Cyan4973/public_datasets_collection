#!/usr/bin/env bash
# Fetch the 191 pinned NeuroVault collection 1435 FSL FEAT subject-level
# ZStatistic maps listed in selection.tsv, plus the license page, collection
# record and one-page image listing that validate them. Sequential, resumable,
# polite to neurovault.org. API file URLs are http://; selection.tsv pins the
# https:// form.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="neurovault_c1435_fsl_feat_subject_zstat_map_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MAP_DIR="$DOWNLOAD_DIR/maps"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
PY="$RECIPE_DIR/scripts/nv_zstat.py"
API="https://neurovault.org/api"
UA="openzl-public-datasets-neurovault-c1435/1.0"
EXPECTED_MAPS=191
EXPECTED_MAP_BYTES=35105293

mkdir -p "$MAP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  # small metadata objects: bounded time is fine here
  local url="$1" out="$2"
  rm -f "$out.part"
  curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

python3 -I "$PY" selftest

# 1. license evidence (NeuroVault FAQ item 13: all public data distributed under CC0)
fetch_small "https://neurovault.org/FAQ" "$DOWNLOAD_DIR/neurovault_faq.html"
python3 -I "$PY" check-license --faq "$DOWNLOAD_DIR/neurovault_faq.html"

# 2. collection record (public, expected name/owner)
fetch_small "$API/collections/1435/?format=json" "$DOWNLOAD_DIR/collection_1435.json"
python3 -I "$PY" check-collection --record "$DOWNLOAD_DIR/collection_1435.json"

# 3. one-page image listing; every pinned row must still match (name, size, url, map_type)
fetch_small "$API/collections/1435/images/?format=json&limit=1000" "$DOWNLOAD_DIR/images_1435.json"
python3 -I "$PY" check-listing --selection "$SELECTION" --listing "$DOWNLOAD_DIR/images_1435.json"

# 4. maps, sequentially, resumable, each validated before acceptance
count=0
total=0
CHECKSUMS_TMP="$DOWNLOAD_DIR/checksums.tsv.tmp"
printf 'api_id\tfile_size\tsha256\n' > "$CHECKSUMS_TMP"
while IFS=$'\t' read -r api_id study subject stat_file contrast file_size url; do
  [[ "$api_id" == "api_id" ]] && continue
  [[ -n "$api_id" ]] || continue
  target="$MAP_DIR/$api_id.nii.gz"
  sha=""
  if [[ -f "$target" ]]; then
    if sha="$(python3 -I "$PY" check-nifti --gz "$target" --size "$file_size")"; then
      echo "validated existing $api_id ($study $subject $stat_file)"
    else
      echo "existing $target invalid; refetching"
      rm -f "$target"
      sha=""
    fi
  fi
  if [[ -z "$sha" ]]; then
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -ge "$file_size" ]]; then
      rm -f "$part"
    fi
    echo "fetch $api_id $study $subject $stat_file <- $url"
    curl -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url"
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$file_size" ]]; then
      echo "size mismatch for $api_id: got $actual expected $file_size" >&2
      rm -f "$part"
      exit 1
    fi
    if ! sha="$(python3 -I "$PY" check-nifti --gz "$part" --size "$file_size")"; then
      echo "semantic validation failed for $api_id ($study $subject $stat_file); rejecting payload" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
    sleep 0.5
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
