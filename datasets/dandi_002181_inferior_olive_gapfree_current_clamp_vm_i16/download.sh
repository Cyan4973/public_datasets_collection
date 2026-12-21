#!/usr/bin/env bash
# Download the 49 pinned gap-free current-clamp ABF2 recordings of DANDI:002181
# (draft, CC-BY-4.0) from their content-addressed S3 blobs, plus the dandiset
# version record and the 49 asset records. Every file is checked for size,
# dandi:sha2-256 and the exact ABF2 header configuration before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ABF_DIR="$DOWNLOAD_DIR/abf"
META_DIR="$DOWNLOAD_DIR/metadata"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SELECTION="$RECIPE_DIR/selection.tsv"
API="https://api.dandiarchive.org/api"
S3="https://dandiarchive.s3.amazonaws.com/blobs"
UA="openzl-public-datasets-dandi002181/1.0"
EXPECTED_FILES=49
EXPECTED_BYTES=1120142848

mkdir -p "$ABF_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/io2181.py")

"${TOOL[@]}" selftest

fetch_small() { # url dest max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. License / access record and the 49 asset records (sha256, size, path, blob).
fetch_small "$API/dandisets/002181/versions/draft/" "$META_DIR/dandiset_version.json" 2000000
while IFS=$'\t' read -r -u 3 _sub _ses _path asset_id _rest; do
  fetch_small "$API/assets/$asset_id/" "$META_DIR/asset_$asset_id.json" 1000000
done 3< <(tail -n +2 "$SELECTION")
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --selection "$SELECTION"

# 2. The recordings themselves, resumable, from the content-addressed blobs.
fetched=0
cached=0
while IFS=$'\t' read -r -u 3 _sub _ses path asset_id blob size sha _rest; do
  dest="$ABF_DIR/${path//\//__}"
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(stat -c %s "$dest")" = "$size" ] \
     && [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$sha" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$dest"
  url="$S3/${blob:0:3}/${blob:3:3}/$blob"
  ok=0
  for attempt in 1 2 3; do
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -gt "$size" ]; then
      rm -f "$dest.part"
    fi
    if [ ! -f "$dest.part" ] || [ "$(stat -c %s "$dest.part")" -lt "$size" ]; then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
        --output "$dest.part" "$url" || true
    fi
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" = "$size" ]; then
      if [ "$(sha256sum "$dest.part" | cut -d' ' -f1)" = "$sha" ]; then
        ok=1
        break
      fi
      echo "sha256 mismatch for $path (attempt $attempt); refetching" >&2
      rm -f "$dest.part"
    fi
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch $path (blob $blob) with size $size and sha256 $sha" >&2
    exit 1
  fi
  "${TOOL[@]}" check-file "$dest.part" --path "$path" --selection "$SELECTION"
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  echo "fetched path=$path asset=$asset_id bytes=$size"
done 3< <(tail -n +2 "$SELECTION")
echo "fetch_pass fetched=$fetched cached=$cached"

# 3. Final pass: every pinned file present with the right size, sha256 and header.
count=0
bytes=0
while IFS=$'\t' read -r -u 3 _sub _ses path _aid _blob size sha _rest; do
  dest="$ABF_DIR/${path//\//__}"
  [ "$(stat -c %s "$dest")" = "$size" ] || { echo "FATAL: size mismatch $dest" >&2; exit 1; }
  [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$sha" ] || { echo "FATAL: sha256 mismatch $dest" >&2; exit 1; }
  "${TOOL[@]}" check-file "$dest" --path "$path" --selection "$SELECTION" > /dev/null
  count=$((count + 1))
  bytes=$((bytes + size))
done 3< <(tail -n +2 "$SELECTION")
[ "$count" = "$EXPECTED_FILES" ] || { echo "FATAL: expected $EXPECTED_FILES files, checked $count" >&2; exit 1; }
[ "$bytes" = "$EXPECTED_BYTES" ] || { echo "FATAL: expected $EXPECTED_BYTES bytes, found $bytes" >&2; exit 1; }
stray="$(find "$ABF_DIR" -type f ! -name '*.abf' | wc -l)"
[ "$stray" = "0" ] || echo "warning: $stray non-.abf files (partials) remain in $ABF_DIR"

echo "download_summary files=$count abf_bytes=$bytes"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
