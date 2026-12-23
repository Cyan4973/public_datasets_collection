#!/usr/bin/env bash
# Fetch only the pinned FAIR-MAST level-1 objects listed in sources.tsv: per
# selected shot, xmo/omaha_1lz/.zarray, .zattrs and its 16 Blosc/LZ4 chunks, plus
# xmo/time/.zarray and the first and last xmo/time chunks (dt check), plus
# amc/plasma_current/.zarray, .zattrs and its single chunk 0 (plasma-present check).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_xmo_omaha_mirnov_coil_adc_codes_i16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-fairmast-xmo-download/1.0"
EXPECTED_SHOTS="$(($(wc -l < "$RECIPE_DIR/selected_shots.tsv") - 1))"
EXPECTED_OBJECTS="2232"
EXPECTED_BYTES=504166071

mkdir -p "$DOWNLOAD_DIR/shots" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID shots=$EXPECTED_SHOTS"

# Liveness: one-byte range GET on the first pinned chunk.
first_url="$(awk -F'\t' '$1=="chunk" {print $6; exit}' "$RECIPE_DIR/sources.tsv")"
curl --globoff -fsS -L --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
  -r 0-0 -o /dev/null "$first_url" || { echo "source endpoint not reachable: $first_url" >&2; exit 1; }

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r kind shot name size md5 url; do
  [[ "$kind" == "kind" ]] && continue
  case "$kind" in
    meta|chunk) sub="omaha_1lz" ;;
    time_meta|time_chunk) sub="time" ;;
    ip_meta|ip_chunk) sub="ip" ;;
    *) echo "unknown source kind $kind" >&2; exit 1 ;;
  esac
  target="$DOWNLOAD_DIR/shots/$shot/$sub/$name"
  mkdir -p "$(dirname "$target")"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    :
  else
    rm -f "$target"
    curl --globoff -fsS -L -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$target.part" "$url"
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size" ]]; then
    echo "size mismatch $target expected=$size actual=$actual" >&2
    rm -f "$target"
    exit 1
  fi
  if ! printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    echo "MD5 (S3 ETag) mismatch $target" >&2
    rm -f "$target"
    exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 210 == 0 )); then
    echo "progress objects=$count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_OBJECTS" ]] || { echo "object count $count != $EXPECTED_OBJECTS" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }

# Semantic validation: pinned array layout and signal attributes per shot, a
# well-formed Blosc/LZ4 float32 header per coil chunk (typesize 4, nbytes =
# chunk*4, cbytes == file size), a 0.5 us time axis, and the pinned
# amc/plasma_current layout, attributes (kA) and chunk header.
python3 -I "$RECIPE_DIR/scripts/fairmast_xmo.py" validate-downloads \
  --download-dir "$DOWNLOAD_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --shots "$RECIPE_DIR/selected_shots.tsv" --expected-shots "$EXPECTED_SHOTS"

# Drop shot directories left over from an earlier selection (not pinned now).
pruned=0
for dir in "$DOWNLOAD_DIR"/shots/*/; do
  [[ -d "$dir" ]] || continue
  shot="$(basename "$dir")"
  if ! awk -F'\t' -v s="$shot" 'NR>1 && $4==s {found=1} END {exit !found}' "$RECIPE_DIR/selected_shots.tsv"; then
    rm -rf -- "$dir"
    pruned=$((pruned + 1))
  fi
done
echo "pruned_unpinned_shot_dirs=$pruned"

echo "[$(date -Is)] download done dataset=$DATASET_ID objects=$count bytes=$bytes fetched_this_run=$fetched"
