#!/usr/bin/env bash
# Fetch the 60 pinned lwe_precipitation_rate frames (15th of each month,
# 12:00 UTC, 2021-01..2025-12) as OPeNDAP DAP2 binary subsets from the
# thredds.met.no dodsC endpoint, plus each file's small .das attribute text.
# One request at a time (the server asks for no parallel sessions). Every
# frame is decoded and validated before it is accepted; HTML/error bodies,
# wrong lengths, wrong timestamps, wrong grids or degenerate frames are fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="metno_nordic_radar_composite_precip_rate_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FILE_LIST="$RECIPE_DIR/file_list.tsv"
FILE_LIST_SHA256="79ef7694be6d3c54140747e438994646eb0ba29eb92f806419aa110093d06e24"
PY="$RECIPE_DIR/scripts/metno_radar.py"
UA="openzl-public-datasets-metno-radar/1.0"
DAP_BASE="https://thredds.met.no/thredds/dodsC/remotesensing/reflectivity-nordic"
EXPECTED_DODS_BYTES=14475715
MAX_ATTEMPTS=5

mkdir -p "$DOWNLOAD_DIR/dods" "$DOWNLOAD_DIR/das" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual="$(sha256sum "$FILE_LIST" | cut -d' ' -f1)"
if [ "$actual" != "$FILE_LIST_SHA256" ]; then
  echo "FATAL: file_list.tsv sha256 $actual != pinned $FILE_LIST_SHA256" >&2
  exit 1
fi

CURL=(curl --fail --silent --show-error --location --user-agent "$UA"
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 120)

# Liveness: the server ignores Range on .dods, so ask for a tiny strided
# subset of the first pinned frame instead of a one-byte range.
first_rel="$(awk -F'\t' 'NR==2{print $2}' "$FILE_LIST")"
first_t="$(awk -F'\t' 'NR==2{print $3}' "$FILE_LIST")"
probe="$DOWNLOAD_DIR/liveness.dods"
"${CURL[@]}" --max-time 120 -o "$probe" \
  "$DAP_BASE/$first_rel.dods?lwe_precipitation_rate.lwe_precipitation_rate%5B$first_t%5D%5B0:500:2133%5D%5B0:500:1693%5D"
if ! head -c 9 "$probe" | grep -q '^Dataset {' || ! grep -aq $'^Data:$' "$probe"; then
  echo "FATAL: liveness probe did not return a DAP2 binary response" >&2
  head -c 300 "$probe" >&2 || true
  exit 1
fi
rm -f "$probe"
echo "liveness ok"

sha_tmp="$DOWNLOAD_DIR/sha256.tsv.tmp"
: > "$sha_tmp"
n=0
tail -n +2 "$FILE_LIST" | while IFS=$'\t' read -r date rel tidx epoch size_mb modified nodes missing; do
  n=$((n + 1))
  dods="$DOWNLOAD_DIR/dods/$date.dods"
  das="$DOWNLOAD_DIR/das/$date.das"
  if [ ! -s "$das" ]; then
    "${CURL[@]}" --max-time 300 -o "$das.part" "$(python3 -I "$PY" url --file-list "$FILE_LIST" --date "$date" --kind das)"
    mv "$das.part" "$das"
  fi
  if [ -s "$dods" ] && python3 -I "$PY" check --file-list "$FILE_LIST" --date "$date" --dods "$dods" --das "$das" >/dev/null 2>&1; then
    echo "[$n] $date present"
  else
    rm -f "$dods"
    url="$(python3 -I "$PY" url --file-list "$FILE_LIST" --date "$date" --kind dods)"
    ok=0
    for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
      rm -f "$dods.part"  # no resume: the server ignores Range on .dods
      echo "[$(date -Is)] [$n] $date t=$tidx attempt=$attempt"
      if "${CURL[@]}" -o "$dods.part" "$url"; then
        got="$(stat -c %s "$dods.part")"
        if [ "$got" != "$EXPECTED_DODS_BYTES" ]; then
          echo "  wrong size $got (expected $EXPECTED_DODS_BYTES): $(head -c 200 "$dods.part" | tr -c '[:print:]' ' ')"
        elif python3 -I "$PY" check --file-list "$FILE_LIST" --date "$date" --dods "$dods.part" --das "$das"; then
          mv "$dods.part" "$dods"
          ok=1
          break
        fi
      fi
      sleep $((attempt * 10))
    done
    if [ "$ok" != 1 ]; then
      echo "FATAL: could not fetch a valid frame for $date after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
  fi
  printf '%s\t%s\n' "$date" "$(sha256sum "$dods" | cut -d' ' -f1)" >> "$sha_tmp"
done

count="$(wc -l < "$sha_tmp")"
want="$(($(wc -l < "$FILE_LIST") - 1))"
if [ "$count" != "$want" ]; then
  echo "FATAL: $count validated frames != $want pinned" >&2
  exit 1
fi
mv "$sha_tmp" "$DOWNLOAD_DIR/sha256.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID frames=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
