#!/usr/bin/env bash
# Fetch the nine CC0 Movebank Data Repository packages of the Swiss Ornithological Institute
# "Long term study on migratory movement of Alpine swifts (Apus melba)" (Meier et al. 2020), per colony:
#   - DSpace item JSON + bundle listing (license, DOI, pinned bitstream identity)
#   - README.txt and reference-data.csv (pinned size / MD5 / SHA-256)
#   - <study>-barometer.csv (pinned size + published DSpace MD5; resumable, stall-bounded)
# Light-level, twilight and track files are other quantities and are NOT requested.
# All pins live in scripts/swift_pressure.py (`plan`), the single source of truth.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_alpine_swift_gdl3pam_pressure_hpa_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/swift_pressure.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
MAX_ATTEMPTS=30

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get <url> <out> <max_bytes>
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}

check_pinned() {  # check_pinned <file> <size> <md5> <sha256|"">
  local f="$1" size md5 sha
  size="$(stat -c %s "$f")"
  if [ "$size" -ne "$2" ]; then echo "FATAL: $f size $size != $2" >&2; return 1; fi
  md5="$(md5sum "$f" | cut -d' ' -f1)"
  if [ "$md5" != "$3" ]; then echo "FATAL: $f md5 $md5 != $3" >&2; return 1; fi
  sha="$(sha256sum "$f" | cut -d' ' -f1)"
  if [ -n "$4" ] && [ "$sha" != "$4" ]; then echo "FATAL: $f sha256 $sha != $4" >&2; return 1; fi
  echo "pinned ok: ${f#$DATA_ROOT/} size=$size md5=$md5 sha256=$sha"
}

big_get() {  # big_get <url> <out> <size> <md5>  (resumable, stall-bounded, no hard time limit)
  local url="$1" out="$2" size="$3" md5="$4" attempt=0 have
  if [ -f "$out" ] && check_pinned "$out" "$size" "$md5" ""; then
    echo "cache_hit ${out#$DATA_ROOT/}"
    return 0
  fi
  rm -f "$out"
  while :; do
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -eq "$size" ]; then break; fi
    if [ "$have" -gt "$size" ]; then echo "oversized partial; restarting"; rm -f "$out.part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: ${out#$DATA_ROOT/} incomplete after $MAX_ATTEMPTS attempts ($have of $size bytes)" >&2
      return 1
    fi
    echo "[$(date -Is)] fetching ${out#$DATA_ROOT/} from offset $have of $size (attempt $attempt)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 4096)) --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null; then
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$out.part" "$size" "$md5" ""; then
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

PLAN="$("${PY[@]}" plan)"
[ "$(printf '%s\n' "$PLAN" | wc -l)" -eq 9 ] || { echo "FATAL: plan does not list 9 sites" >&2; exit 1; }

# 1. metadata, README, reference data for every site (cheap; validated before any big file)
while read -r slug item baro_uuid baro_size baro_md5 ref_uuid ref_size ref_md5 ref_sha rd_uuid rd_size rd_md5 rd_sha; do
  d="$DOWNLOAD_DIR/$slug"
  mkdir -p "$d"
  small_get "$API/items/$item" "$d/item.json" 2000000
  small_get "$API/items/$item/bundles?embed=bitstreams" "$d/bundles.json" 2000000
  small_get "$API/bitstreams/$rd_uuid/content" "$d/README.txt" 200000
  check_pinned "$d/README.txt" "$rd_size" "$rd_md5" "$rd_sha"
  small_get "$API/bitstreams/$ref_uuid/content" "$d/reference-data.csv" 200000
  check_pinned "$d/reference-data.csv" "$ref_size" "$ref_md5" "$ref_sha"
  "${PY[@]}" check-meta --data-root "$DATA_ROOT" --site "$slug"
done <<< "$PLAN"

# 2. barometer CSVs (resumable), each followed by a semantic header/row check
while read -r slug item baro_uuid baro_size baro_md5 rest; do
  big_get "$API/bitstreams/$baro_uuid/content" "$DOWNLOAD_DIR/$slug/barometer.csv" "$baro_size" "$baro_md5"
  "${PY[@]}" check-csv --data-root "$DATA_ROOT" --site "$slug"
done <<< "$PLAN"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
