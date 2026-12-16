#!/usr/bin/env bash
# Fetch the 324 pinned Terrarium z12 tiles (S3 versionId-pinned URLs) listed in
# sources.tsv, enforce pinned size + MD5 (= single-part S3 ETag), then
# structurally validate every PNG (signature, chunk CRCs, IHDR 256x256 depth 8
# colour type 2 non-interlaced, contiguous IDAT, complete zlib stream).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="mapzen_terrarium_3dep_z12_elevation_fixed_i32"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-terrarium-download/1.0"
EXPECTED_COUNT=324
EXPECTED_BYTES=35762458

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r z x y size_bytes md5 version_id last_modified imagery_sources url; do
  [[ "$z" != "z" ]] || continue
  name="$(printf 'z%s_x%04d_y%04d' "$z" "$x" "$y")"
  target="$TILE_DIR/$name.png"
  if [[ -s "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]] \
    && printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    :
  else
    rm -f "$target"
    part="$target.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") >= size_bytes )); then
      rm -f "$part"
    fi
    curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 2000000 \
      --user-agent "$UA" --output "$part" "$url"
    mv "$part" "$target"
    fetched=$((fetched + 1))
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "size mismatch tile=$name expected=$size_bytes actual=$actual" >&2
    rm -f "$target"
    exit 1
  fi
  if ! printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    echo "MD5 mismatch tile=$name (pinned ETag $md5)" >&2
    rm -f "$target"
    exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + actual))
  if (( count % 50 == 0 )); then
    echo "progress tiles=$count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$RECIPE_DIR/sources.tsv"

# Remove tiles left over from an earlier, larger pin list (e.g. the two
# border-proximity exclusions documented in discover.sh step 5).
while IFS= read -r stale; do
  echo "removing unlisted tile $(basename "$stale")"
  rm -f "$stale"
done < <(comm -23 <(cd "$TILE_DIR" && ls -1 -- *.png 2>/dev/null | sort) \
  <(awk -F'\t' 'NR>1{printf "z%s_x%04d_y%04d.png\n",$1,$2,$3}' "$RECIPE_DIR/sources.tsv" | sort) \
  | sed "s|^|$TILE_DIR/|")

[[ "$count" = "$EXPECTED_COUNT" ]] || { echo "unexpected tile count: $count" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected tile bytes: $bytes" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/terrarium.py" check-png "$TILE_DIR"/*.png

echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes fetched_this_run=$fetched"
