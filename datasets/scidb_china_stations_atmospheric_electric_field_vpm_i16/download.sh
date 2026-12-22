#!/usr/bin/env bash
# Fetch the 763 pinned station-day .dta files of ScienceDB DOIs
# 10.57760/sciencedb.space.02503 and 10.57760/sciencedb.space.0033x (V1),
# validate size + MD5 against the ScienceDB file-tree listing, then reject any
# file that does not parse strictly as 'HH:MM:SS value' rows.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="scidb_china_stations_atmospheric_electric_field_vpm_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-scidb-efield-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2 {print $10}' "$RECIPE_DIR/sources.tsv")"
curl -fsSL --max-time 60 --range 0-0 --user-agent "$UA" -o /dev/null "$first_url" \
  || { echo "liveness check failed for download.scidb.cn" >&2; exit 1; }

fetched=0
cached=0
count=0
bytes=0
while IFS=$'\t' read -r dataset_key doi station date filename file_id size_bytes md5 path url; do
  [[ "$dataset_key" != "dataset_key" ]] || continue
  mkdir -p "$DOWNLOAD_DIR/$dataset_key"
  target="$DOWNLOAD_DIR/$dataset_key/$filename"
  if [[ -s "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" = "$md5" ]]; then
    cached=$((cached + 1))
  else
    rm -f "$target"
    ok=0
    for attempt in 1 2 3; do
      curl --globoff -fL -C - --silent --show-error \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
        --user-agent "$UA" --output "$target.part" "$url" </dev/null || true
      if [[ -s "$target.part" ]] && [[ "$(stat -c %s "$target.part")" = "$size_bytes" ]] \
        && [[ "$(md5sum "$target.part" | awk '{print $1}')" = "$md5" ]]; then
        mv "$target.part" "$target"
        ok=1
        break
      fi
      actual=$( [[ -e "$target.part" ]] && stat -c %s "$target.part" || echo 0 )
      if [[ "$actual" -ge "$size_bytes" ]]; then
        echo "bad payload attempt=$attempt file=$dataset_key/$filename size=$actual (expected $size_bytes); refetching" >&2
        rm -f "$target.part"
      else
        echo "partial payload attempt=$attempt file=$dataset_key/$filename size=$actual/$size_bytes; resuming" >&2
      fi
      sleep 5
    done
    [[ "$ok" = 1 ]] || { echo "failed to fetch $dataset_key/$filename" >&2; exit 1; }
    fetched=$((fetched + 1))
  fi
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
  if (( count % 50 == 0 )); then
    echo "[$(date -Is)] progress files=$count bytes=$bytes fetched=$fetched cached=$cached"
  fi
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = 763 ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" = 919495763 ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/efield.py" check-download \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched=$fetched cached=$cached"
