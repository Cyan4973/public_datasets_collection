#!/usr/bin/env bash
# Fetch the 30 pinned CC0 Movebank Data Repository Argos tracking CSVs whose argos:calcul-freq column is
# published on the 0.1 Hz lattice (scripts/studies.tsv: handle, item uuid, bitstream uuid, size, MD5, DOI).
# For each study: DSpace item JSON + bundle listing (license dc.rights must be exactly 'CC0 1.0 Universal',
# pinned bitstream identity), then the CSV (resumable, stall-bounded, pinned size + published MD5), then a
# full header/token stream check. Total CSV bytes: 194,933,392.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="movebank_argos_ptt_calculated_transmit_frequency_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/argos_freq.py")
UA="openzl-public-datasets-movebank/1.0"
API="https://datarepository.movebank.org/server/api/core"
MAX_ATTEMPTS=40

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/csv" "$LOG_DIR"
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

check_pinned() {  # check_pinned <file> <size> <md5>
  local f="$1" size md5
  size="$(stat -c %s "$f")"
  if [ "$size" -ne "$2" ]; then echo "FATAL: $f size $size != $2" >&2; return 1; fi
  md5="$(md5sum "$f" | cut -d' ' -f1)"
  if [ "$md5" != "$3" ]; then echo "FATAL: $f md5 $md5 != $3" >&2; return 1; fi
  echo "pinned ok: ${f#$DATA_ROOT/} size=$size md5=$md5"
}

big_get() {  # big_get <url> <out> <size> <md5>  (resumable, stall-bounded, no hard time limit)
  local url="$1" out="$2" size="$3" md5="$4" attempt=0 have
  if [ -f "$out" ] && check_pinned "$out" "$size" "$md5"; then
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
    echo "[$(date -Is)] fetching ${out#$DATA_ROOT/} from offset $have (attempt $attempt)"
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 4096)) --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null; then
      echo "curl interrupted (attempt $attempt); resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_pinned "$out.part" "$size" "$md5"; then
    rm -f "$out.part"
    return 1
  fi
  mv "$out.part" "$out"
}

# 1. item metadata + bundle listings for every pinned study (license and identity checked before any CSV)
while IFS=$'\t' read -r handle item bitstream size md5 doi name; do
  case "$handle" in '#'*|'') continue ;; esac
  num="${handle##*.}"
  small_get "$API/items/$item" "$DOWNLOAD_DIR/meta/move$num.item.json" 5000000
  small_get "$API/items/$item/bundles?embed=bitstreams&size=50" "$DOWNLOAD_DIR/meta/move$num.bundles.json" 5000000
done < "$RECIPE_DIR/scripts/studies.tsv"
"${PY[@]}" check-meta --data-root "$DATA_ROOT"

# 2. the CSVs (pinned size + DSpace MD5), then a full header / token check of each
while IFS=$'\t' read -r handle item bitstream size md5 doi name; do
  case "$handle" in '#'*|'') continue ;; esac
  num="${handle##*.}"
  echo "[$(date -Is)] $handle ($name)"
  big_get "$API/bitstreams/$bitstream/content" "$DOWNLOAD_DIR/csv/move$num.csv" "$size" "$md5"
done < "$RECIPE_DIR/scripts/studies.tsv"
"${PY[@]}" check-csv --data-root "$DATA_ROOT"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
