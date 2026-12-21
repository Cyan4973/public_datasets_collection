#!/usr/bin/env bash
# Fetch the six frozen annual files 2018-2023 of Fiskeridirektoratet's open
# data 'fangstdata (seddel) koblet med fartoydata'
# (https://register.fiskeridir.no/uttrekk/fangstdata_<YEAR>.csv.zip).
# 2024+ files are regenerated daily upstream and are deliberately not used.
# Each zip must match its pin in scripts/pins.tsv: byte size, a single member
# fangstdata_<YEAR>.csv with pinned CRC32 and uncompressed size, the required
# CSV columns in the header, a full inflate that passes the CRC check, and the
# pinned sha256 when one is recorded. Resumable (curl -C -, stall-based abort).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fiskeridir_landing_notes_product_weight_10g_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

BASE="https://register.fiskeridir.no/uttrekk"
PY="$RECIPE_DIR/scripts/fangst.py"
PINS="$RECIPE_DIR/scripts/pins.tsv"
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
python3 -I "$PY" selftest

while IFS=$'\t' read -r -u 3 year zip_bytes member crc usize lastmod sha; do
  [[ "$year" == "year" ]] && continue
  name="fangstdata_${year}.csv.zip"
  target="$DL_DIR/$name"
  url="$BASE/$name"
  if [[ -f "$target" ]] && python3 -I "$PY" validate-zip --file "$target" --year "$year" \
       --recipe-dir "$RECIPE_DIR" --full >/dev/null 2>&1; then
    echo "cache_hit $name"
    continue
  fi
  rm -f "$target"
  ok=0
  for attempt in 1 2 3; do
    have=0
    [[ -f "$target.part" ]] && have=$(stat -c %s "$target.part")
    if (( have > zip_bytes )); then
      echo "partial $name larger than pin ($have > $zip_bytes); restarting" >&2
      rm -f "$target.part"; have=0
    fi
    if (( have < zip_bytes )); then
      echo "fetch $url (have $have of $zip_bytes bytes, attempt $attempt)"
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
           --speed-limit 1024 --speed-time 120 -o "$target.part" "$url" \
        || { echo "curl failed for $name (attempt $attempt)" >&2; sleep $((attempt * 15)); continue; }
    fi
    if python3 -I "$PY" validate-zip --file "$target.part" --year "$year" --recipe-dir "$RECIPE_DIR" --full; then
      mv "$target.part" "$target"; ok=1; break
    fi
    echo "validation failed for $name (attempt $attempt); discarding partial" >&2
    rm -f "$target.part"
    sleep $((attempt * 15))
  done
  if [[ "$ok" != 1 ]]; then
    echo "giving up on $name ($url); if upstream regenerated the file, re-pin scripts/pins.tsv" >&2
    exit 1
  fi
done 3< "$PINS"

(cd "$DL_DIR" && sha256sum fangstdata_20*.csv.zip > SHA256SUMS)
cat "$DL_DIR/SHA256SUMS"
bytes=$(cat "$DL_DIR"/fangstdata_20*.csv.zip | wc -c)
echo "[$(date -Is)] download done files=$(ls "$DL_DIR"/fangstdata_20*.csv.zip | wc -l) bytes=$bytes"
