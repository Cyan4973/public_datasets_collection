#!/usr/bin/env bash
# Fetch only the pinned CONUS404 hourly zarr objects listed in sources.tsv from
# the USGS HyTEST OSN mirror: the consolidated .zmetadata, the time chunks that
# cover the selected blocks, and the 48 MLCAPE chunks of each of 3 pinned
# 144-hour time blocks (size + MD5 = S3 ETag checked per object).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_hytest_conus404_hourly_mlcape_f32"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
STORE="https://usgs.osn.mghpcc.org/hytest/conus404/conus404_hourly.zarr"
UA="openzl-public-datasets-conus404-mlcape-download/1.0"
EXPECTED_OBJECTS=147
EXPECTED_BYTES=1265875536

mkdir -p "$DOWNLOAD_DIR/MLCAPE" "$DOWNLOAD_DIR/time" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
command -v zstd >/dev/null || { echo "zstd CLI required for payload validation" >&2; exit 1; }

# Liveness: one-byte range GET on the first pinned MLCAPE chunk.
first_url="$(awk -F'\t' '$1=="chunk" {print $6; exit}' "$RECIPE_DIR/sources.tsv")"
curl -fsS -L --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
  -r 0-0 -o /dev/null "$first_url" || { echo "source endpoint not reachable: $first_url" >&2; exit 1; }

# Consolidated zarr metadata (small; layout is validated semantically below,
# not by checksum, because the store-wide file changes when variables are added).
curl -fsS -L --max-time 300 --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" \
  -o "$DOWNLOAD_DIR/zmetadata.json.part" "$STORE/.zmetadata"
mv "$DOWNLOAD_DIR/zmetadata.json.part" "$DOWNLOAD_DIR/zmetadata.json"
echo "zmetadata md5=$(md5sum "$DOWNLOAD_DIR/zmetadata.json" | cut -d' ' -f1) bytes=$(stat -c %s "$DOWNLOAD_DIR/zmetadata.json")"

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r kind block key size md5 url; do
  [[ "$kind" == "kind" ]] && continue
  target="$DOWNLOAD_DIR/$key"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]] && \
     printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    :
  else
    rm -f "$target"
    curl -fsS -L -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$target.part" "$url"
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size" ]]; then
    echo "size mismatch $target expected=$size actual=$actual" >&2
    rm -f "$target"; exit 1
  fi
  if ! printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    echo "MD5 (S3 ETag) mismatch $target" >&2
    rm -f "$target"; exit 1
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
  if (( count % 24 == 0 )); then
    echo "progress objects=$count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_OBJECTS" ]] || { echo "object count $count != $EXPECTED_OBJECTS" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }

# Drop objects not pinned in the current sources.tsv.
pruned=0
while IFS= read -r -d '' f; do
  rel="${f#"$DOWNLOAD_DIR"/}"
  if ! awk -F'\t' -v k="$rel" 'NR>1 && $3==k {found=1} END {exit !found}' "$RECIPE_DIR/sources.tsv"; then
    rm -f -- "$f"; pruned=$((pruned + 1))
  fi
done < <(find "$DOWNLOAD_DIR/MLCAPE" "$DOWNLOAD_DIR/time" -type f -print0)
echo "pruned_unpinned_objects=$pruned"

# Semantic validation: pinned zarr layout/attributes, every MLCAPE chunk is a zstd
# frame decompressing to exactly 144*175*175*4 bytes, time chunks hourly-contiguous.
python3 -I "$RECIPE_DIR/scripts/conus404_mlcape.py" validate-downloads \
  --download-dir "$DOWNLOAD_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID objects=$count bytes=$bytes fetched_this_run=$fetched"
