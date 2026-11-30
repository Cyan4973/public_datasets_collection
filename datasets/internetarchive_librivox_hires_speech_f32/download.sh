#!/usr/bin/env bash
# Fetch the 7 pinned 192 kHz mono IEEE-float32 LibriVox chapter recordings
# (Geoffrey Edwards, Internet Archive) plus rights evidence.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="internetarchive_librivox_hires_speech_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/meta"
AUDIO_DIR="$DOWNLOAD_DIR/audio"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINNED="$RECIPE_DIR/scripts/pinned_files.tsv"
UA="openzl-public-datasets-librivox-hires/1.0"
IA="https://archive.org"

mkdir -p "$META_DIR" "$AUDIO_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/wavecodec.py" selftest

fetch_small() {
  # Small metadata/evidence documents: always refreshed, bounded in time and size.
  local url="$1" out="$2"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 20000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
  echo "fetched url=$url bytes=$(wc -c < "$out" | tr -d ' ')"
}

fetch_small "$IA/metadata/pseudodionysius" "$META_DIR/pseudodionysius.metadata.json"
fetch_small "$IA/metadata/buddhistpsalms" "$META_DIR/buddhistpsalms.metadata.json"
fetch_small "$IA/metadata/divinenames_2608_librivox/metadata" "$META_DIR/divinenames_2608_librivox.metadata.json"
fetch_small "$IA/metadata/buddhistpsalms_2603_librivox/metadata" "$META_DIR/buddhistpsalms_2603_librivox.metadata.json"
fetch_small "https://librivox.org/pages/public-domain/" "$META_DIR/librivox_public_domain_policy.html"

python3 -I "$RECIPE_DIR/scripts/check_download.py" evidence \
  --pinned "$PINNED" --meta-dir "$META_DIR" \
  --policy-page "$META_DIR/librivox_public_domain_policy.html"

total=0
while IFS=$'\t' read -r sample_id item file_name size_bytes md5 sha1 container data_offset data_bytes origination; do
  [ "$sample_id" = "sample_id" ] && continue
  out="$AUDIO_DIR/$file_name"
  url="$IA/download/$item/$file_name"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$size_bytes" ]; then
    echo "cache_hit file=$file_name bytes=$size_bytes"
  else
    rm -f "$out"
    if [ -f "$out.part" ] && [ "$(wc -c < "$out.part" | tr -d ' ')" -gt "$size_bytes" ]; then
      echo "discarding oversized partial $out.part"
      rm -f "$out.part"
    fi
    echo "downloading url=$url expected_bytes=$size_bytes"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    got="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$got" != "$size_bytes" ]; then
      echo "FATAL: $file_name size $got != pinned $size_bytes (partial kept for resume)" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! printf '%s  %s\n' "$md5" "$out" | md5sum --check --status; then
    echo "FATAL: md5 mismatch for $file_name; removing it" >&2
    rm -f "$out"
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/check_download.py" file \
    --pinned "$PINNED" --sample-id "$sample_id" --path "$out"
  total=$((total + size_bytes))
done < "$PINNED"

echo "audio_files_ok count=$(($(wc -l < "$PINNED") - 1)) bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
