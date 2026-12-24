#!/usr/bin/env bash
# Download 60 pinned Cassini MIMI INCA daily pulse-height-analysis products
# (PDS4 bundle cassini-mimi-inca-raw, collection data-pha, NASA PDS PPI):
# IPHA0_<yyyyddd>_0004.CSV plus its PDS4 label IPHA0_<yyyyddd>_0004.xml.
#
# days.tsv pins, per day, the CSV size, the CSV md5 (from the PDS4 label),
# the 'sci' record count and the sha256 of the label itself (resolved by
# discover.sh on 2026-12-23).
#
# Validation per day (all fatal):
#   - label sha256 equals the pinned value
#   - CSV size and md5 equal the pinned values (= the label's file_size/md5)
#   - scripts/inca_pha.py validate: label/field layout (field 17/18 =
#     Pulse_Height_Front/Rear, 0..255), CSV header names at 0-based 16/17,
#     the six summary rows, 22 fields per row, only "sci" data rows, integer
#     pulse heights in 0..255, sci row count == label records, observed
#     min/max == the file's own summary rows
#
# Transfers are resumable (.part + curl -C -) and stall-bounded, never
# time-bounded; PDS PPI intermittently answers 503, hence the retries.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE="https://pds-ppi.igpp.ucla.edu/data/cassini-mimi-inca-raw/data-pha"
DAYS_TSV="$RECIPE_DIR/days.tsv"
EXPECTED_DAYS=60
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

python3 -I -B "$RECIPE_DIR/scripts/inca_pha.py" selftest

n_days="$(tail -n +2 "$DAYS_TSV" | grep -c .)"
[ "$n_days" -eq "$EXPECTED_DAYS" ] || { echo "FATAL: days.tsv has $n_days rows, expected $EXPECTED_DAYS"; exit 1; }

# fetch URL OUT : resumable, stall-bounded, with an outer retry loop.
fetch() {
  local url="$1" out="$2" attempt=0
  while :; do
    attempt=$((attempt + 1))
    if curl --globoff -fsSL -C - --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 -A "$UA" -o "$out.part" "$url"; then
      mv "$out.part" "$out"
      return 0
    fi
    if [ "$attempt" -ge 6 ]; then echo "FATAL: download failed url=$url"; return 1; fi
    echo "retry attempt=$attempt url=$url"
    sleep $((attempt * 20))
  done
}

ok=0
while IFS=$'\t' read -r day fname year size md5 records label_sha; do
  [ "$day" = "day" ] && continue
  lab="$DL_DIR/${fname%.CSV}.xml"
  csv="$DL_DIR/$fname"
  if [ -s "$lab" ] && [ "$(sha256sum "$lab" | cut -d' ' -f1)" != "$label_sha" ]; then rm -f "$lab"; fi
  if [ ! -s "$lab" ]; then
    rm -f "$lab.part"
    fetch "$BASE/$year/${fname%.CSV}.xml" "$lab"
  fi
  got="$(sha256sum "$lab" | cut -d' ' -f1)"
  [ "$got" = "$label_sha" ] || { echo "FATAL: day=$day label sha256 $got != pinned $label_sha"; exit 1; }

  if [ -s "$csv" ] && [ "$(stat -c %s "$csv")" = "$size" ] && [ "$(md5sum "$csv" | cut -d' ' -f1)" = "$md5" ]; then
    echo "cache_hit day=$day"
  else
    rm -f "$csv"
    if [ -f "$csv.part" ] && [ "$(stat -c %s "$csv.part")" -gt "$size" ]; then rm -f "$csv.part"; fi
    if [ -f "$csv.part" ] && [ "$(stat -c %s "$csv.part")" -eq "$size" ]; then
      mv "$csv.part" "$csv"   # complete partial from an interrupted run (md5 checked below)
    else
      fetch "$BASE/$year/$fname" "$csv"
    fi
    got_size="$(stat -c %s "$csv")"
    if [ "$got_size" != "$size" ]; then echo "FATAL: day=$day size $got_size != pinned $size"; rm -f "$csv"; exit 1; fi
    got_md5="$(md5sum "$csv" | cut -d' ' -f1)"
    if [ "$got_md5" != "$md5" ]; then echo "FATAL: day=$day md5 $got_md5 != pinned $md5"; rm -f "$csv"; exit 1; fi
  fi
  if ! python3 -I -B "$RECIPE_DIR/scripts/inca_pha.py" validate "$csv" "$lab" "$day" "$size" "$md5" "$records"; then
    echo "FATAL: day=$day failed semantic validation"; exit 1
  fi
  echo "downloaded day=$day bytes=$size md5=$md5 sci_records=$records"
  ok=$((ok + 1))
done < "$DAYS_TSV"

[ "$ok" -eq "$EXPECTED_DAYS" ] || { echo "FATAL: only $ok/$EXPECTED_DAYS days valid"; exit 1; }
( cd "$DL_DIR" && sha256sum ./*.CSV ./*.xml > SHA256SUMS )
echo "SHA256SUMS sha256=$(sha256sum "$DL_DIR/SHA256SUMS" | cut -d' ' -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID days=$ok bytes=$(du -sb "$DL_DIR" | cut -f1)"
