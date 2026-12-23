#!/usr/bin/env bash
# Download the 340 OpenKBP dose.csv files (plus the repository LICENSE) from
# raw.githubusercontent.com, pinned to one commit of ababier/open-kbp.
# Each file is pinned by exact byte size and Git blob SHA-1 (from the commit
# tree); download.sh records SHA-256 of every file after validation.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_openkbp_hn_imrt_dose_gy_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
COMMIT="ce625e62f3b04203f22bd9d1634f3e8fb0245e46"
RAW_BASE="https://raw.githubusercontent.com/ababier/open-kbp/$COMMIT"
LIST="$RECIPE_DIR/scripts/dose_files.tsv"
LICENSE_BYTES=1069
LICENSE_SHA256="4cbaae7814d2b8cf143186562304da9ddd60d9381a18cc68517bea570bbe3825"
EXPECTED_TOTAL_BYTES=675936906
UA="openzl-public-datasets-openkbp-dose/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

blob_sha1() {  # git blob SHA-1 of file $1 with byte size $2
  { printf 'blob %s\0' "$2"; cat "$1"; } | sha1sum | awk '{print $1}'
}

file_ok() {  # path size blob
  [ -f "$1" ] || return 1
  [ "$(stat -c %s "$1")" = "$2" ] || return 1
  [ "$(blob_sha1 "$1" "$2")" = "$3" ] || return 1
}

fetch() {  # url dest size blob-or-empty sha256-or-empty
  local url="$1" dest="$2" size="$3" blob="$4" sha="$5" attempt part
  part="$dest.part"
  mkdir -p "$(dirname "$dest")"
  for attempt in 1 2 3 4 5 6 7 8; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if { [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$size" ]; } || \
       curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
        --user-agent "$UA" --silent --show-error \
        --output "$part" "$url"; then
      local got
      got="$(stat -c %s "$part")"
      if [ "$got" = "$size" ]; then
        if [ -n "$blob" ] && [ "$(blob_sha1 "$part" "$size")" = "$blob" ]; then
          mv "$part" "$dest"; return 0
        fi
        if [ -n "$sha" ] && [ "$(sha256sum "$part" | awk '{print $1}')" = "$sha" ]; then
          mv "$part" "$dest"; return 0
        fi
        echo "checksum mismatch for $url (attempt $attempt); discarding" >&2
        rm -f "$part"
      else
        echo "size $got != $size for $url (attempt $attempt)" >&2
        [ "$got" -gt "$size" ] && rm -f "$part"
      fi
    else
      echo "curl failed for $url (attempt $attempt)" >&2
    fi
    sleep $((attempt * attempt * 5))
  done
  echo "FATAL: could not fetch $url" >&2
  return 1
}

# Repository LICENSE (MIT), pinned by SHA-256.
license="$DOWNLOAD_DIR/LICENSE"
if [ -f "$license" ] && [ "$(sha256sum "$license" | awk '{print $1}')" = "$LICENSE_SHA256" ]; then
  echo "cache_hit LICENSE"
else
  rm -f "$license"
  fetch "$RAW_BASE/LICENSE" "$license" "$LICENSE_BYTES" "" "$LICENSE_SHA256"
fi
grep -q '^MIT License$' "$license" || { echo "FATAL: LICENSE is not the MIT text" >&2; exit 1; }
grep -q 'Permission is hereby granted, free of charge' "$license" || { echo "FATAL: LICENSE grant text missing" >&2; exit 1; }

# The 340 dose.csv files.
total=0; fetched=0; cached=0
while IFS=$'\t' read -r patient split size blob; do
  [ "$patient" = "patient" ] && continue
  dest="$DOWNLOAD_DIR/$split/$patient/dose.csv"
  if file_ok "$dest" "$size" "$blob"; then
    cached=$((cached + 1))
  else
    rm -f "$dest"
    fetch "$RAW_BASE/provided-data/$split/$patient/dose.csv" "$dest" "$size" "$blob" ""
    fetched=$((fetched + 1))
    if [ $((fetched % 25)) = 0 ]; then echo "[$(date -Is)] fetched=$fetched cached=$cached"; fi
  fi
  total=$((total + size))
done < "$LIST"
echo "files fetched=$fetched cached=$cached pinned_bytes=$total"
[ "$total" = "$EXPECTED_TOTAL_BYTES" ] || { echo "FATAL: pinned total $total != $EXPECTED_TOTAL_BYTES" >&2; exit 1; }

# Semantic validation: header, no LFS pointers, strict int,decimal rows,
# ascending voxel index inside 128^3, 0 <= dose <= 100 Gy, 1-3 decimals.
python3 -I "$RECIPE_DIR/scripts/openkbp_dose.py" validate \
  --downloads "$DOWNLOAD_DIR" --list "$LIST" --sha256-out "$DOWNLOAD_DIR/SHA256SUMS"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
