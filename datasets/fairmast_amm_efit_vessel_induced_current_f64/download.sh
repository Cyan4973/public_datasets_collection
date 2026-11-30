#!/usr/bin/env bash
# Fetch only the pinned FAIR-MAST level-1 amm Zarr objects listed in sources.tsv:
# per selected shot, amm/.zattrs, amm/time/{.zarray,0}, amm/tcutoff/{.zarray,0},
# and for each of the 21 element arrays its .zarray, .zattrs and every in-grid
# Blosc/LZ4 chunk (whole arrays, so verify can check the zero tail past the
# EFIT cut-off).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_amm_efit_vessel_induced_current_f64"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-fairmast-amm-download/1.0"
EXPECTED_SHOTS="$(($(wc -l < "$RECIPE_DIR/selected_shots.tsv") - 1))"
EXPECTED_OBJECTS="$(awk 'NR>1' "$RECIPE_DIR/sources.tsv" | wc -l)"
EXPECTED_BYTES="$(awk -F'\t' 'NR>1 {b+=$4} END {printf "%d", b}' "$RECIPE_DIR/sources.tsv")"
PINNED_OBJECTS=5450
PINNED_BYTES=390627360

mkdir -p "$DOWNLOAD_DIR/shots" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID shots=$EXPECTED_SHOTS objects=$EXPECTED_OBJECTS bytes=$EXPECTED_BYTES"

[[ "$EXPECTED_OBJECTS" == "$PINNED_OBJECTS" && "$EXPECTED_BYTES" == "$PINNED_BYTES" ]] || {
  echo "sources.tsv totals $EXPECTED_OBJECTS/$EXPECTED_BYTES differ from pinned $PINNED_OBJECTS/$PINNED_BYTES" >&2; exit 1; }

# Liveness: one-byte range GET on the first pinned chunk.
first_url="$(awk -F'\t' '$1=="chunk" {print $6; exit}' "$RECIPE_DIR/sources.tsv")"
curl --globoff -fsS -L --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
  -r 0-0 -o /dev/null "$first_url" || { echo "source endpoint not reachable: $first_url" >&2; exit 1; }

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r kind shot name size md5 url; do
  [[ "$kind" == "kind" ]] && continue
  target="$DOWNLOAD_DIR/shots/$shot/amm/$name"
  mkdir -p "$(dirname "$target")"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]] && printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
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
  if (( count % 500 == 0 )); then
    echo "progress objects=$count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_OBJECTS" ]] || { echo "object count $count != $EXPECTED_OBJECTS" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }

# Semantic validation: pinned layout, attributes and channel descriptions per
# shot, the 0.2 ms time grid with tcutoff on it, and a well-formed Blosc/LZ4
# header (typesize 8 for elements / 4 for time, nbytes, cbytes == size) per chunk.
python3 -I "$RECIPE_DIR/scripts/amm_common.py" validate-downloads \
  --layout "$RECIPE_DIR/layout.json" --download-dir "$DOWNLOAD_DIR" \
  --sources "$RECIPE_DIR/sources.tsv" --shots "$RECIPE_DIR/selected_shots.tsv" \
  --expected-shots "$EXPECTED_SHOTS"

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
