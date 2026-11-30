#!/usr/bin/env bash
# Fetch only the pinned FAIR-MAST level-1 rba Zarr objects listed in sources.tsv:
# per selected shot, rba/.zattrs, rba/data/.zarray and every Blosc/LZ4 chunk of
# its grid. Each object is checked against its pinned size and MD5 (= S3 ETag).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fairmast_rba_photron_fast_camera_u8"
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-fairmast-rba-download/1.0"
EXPECTED_SHOTS=21
EXPECTED_OBJECTS=674
EXPECTED_BYTES=465119308

mkdir -p "$DOWNLOAD_DIR/shots" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first pinned chunk.
first_url="$(awk -F'\t' '$1=="chunk" {print $6; exit}' "$RECIPE_DIR/sources.tsv")"
curl --globoff -fsS -L --max-time 60 --retry 5 --retry-delay 5 --retry-all-errors \
  -r 0-0 -o /dev/null "$first_url" || { echo "source endpoint not reachable: $first_url" >&2; exit 1; }

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r kind shot name size md5 url; do
  [[ "$kind" == "kind" ]] && continue
  target="$DOWNLOAD_DIR/shots/$shot/rba/$name"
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
  if (( count % 50 == 0 )); then
    echo "progress objects=$count bytes=$bytes fetched_this_run=$fetched"
  fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_OBJECTS" ]] || { echo "object count $count != $EXPECTED_OBJECTS" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }

# Semantic validation: pinned camera settings and array layout per shot, and a
# well-formed typesize-1 Blosc/LZ4 header (cbytes == file size, nbytes == chunk size) per chunk.
python3 -I "$RECIPE_DIR/scripts/fairmast_rba.py" validate-downloads \
  --download-dir "$DOWNLOAD_DIR" --sources "$RECIPE_DIR/sources.tsv" \
  --shots "$RECIPE_DIR/selected_shots.tsv" --expected-shots "$EXPECTED_SHOTS"

echo "[$(date -Is)] download done dataset=$DATASET_ID objects=$count bytes=$bytes fetched_this_run=$fetched"
