#!/usr/bin/env bash
# Download the DWD CDC daily more_precip station zips (tageswerte_RR_*_hist.zip)
# for stations with Stationshoehe <= 600 m and a >= 30-year name span, from the
# quality-controlled annual historical/ version (all zips dated 10-Jun-2026;
# listing of 2026-12-21: 6156 zips, 4132 selected, 383,867,574 bytes), plus the
# station description file and the terms of use. recent/ is not used.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="dwd_cdc_daily_snow_depth_sh_tag_cm_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DL_DIR/historical"
mkdir -p "$LOG_DIR" "$ZIP_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CDC="https://opendata.dwd.de/climate_environment/CDC"
HIST="$CDC/observations_germany/climate/daily/more_precip/historical/"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
EXPECTED_ZIPS=4132
EXPECTED_BYTES=383867574
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 600)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. Documentation files and listing.
"${CURL_SMALL[@]}" -o "$DL_DIR/Terms_of_use.txt" "$CDC/Terms_of_use.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/RR_Tageswerte_Beschreibung_Stationen.txt" "${HIST}RR_Tageswerte_Beschreibung_Stationen.txt"
"${CURL_SMALL[@]}" -o "$DL_DIR/historical_listing.html" "$HIST"

grep -q 'Creative Commons BY 4.0' "$DL_DIR/Terms_of_use.txt" || { echo "Terms_of_use.txt does not state CC BY 4.0"; exit 1; }
echo "85a0a5765c179c025c664603f76a5c27584cd716a4ae332c8147a111ea39ae73  $DL_DIR/Terms_of_use.txt" | sha256sum -c - \
  || echo "WARNING: Terms_of_use.txt changed since 2026-12-21 (still states CC BY 4.0); review the license text"
head -c 200 "$DL_DIR/RR_Tageswerte_Beschreibung_Stationen.txt" | grep -q '^Stations_id von_datum bis_datum Stationshoehe' \
  || { echo "station description header unexpected"; exit 1; }

# 2. Re-derive the selection from the listing + station file and compare to the pin (name and size).
python3 -I "$SCRIPT_DIR/scripts/discover.py" "$DL_DIR/historical_listing.html" \
  "$DL_DIR/RR_Tageswerte_Beschreibung_Stationen.txt" "$DL_DIR/discovered_files.tsv"
PLAN="$PINNED"
if ! cmp -s <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv"); then
  echo "Selection differs from scripts/pinned_files.tsv (annual version change?):"
  diff <(cut -f1,2 "$PINNED") <(cut -f1,2 "$DL_DIR/discovered_files.tsv") | head -40 || true
  if [[ "${ALLOW_LISTING_DRIFT:-0}" == "1" ]]; then
    echo "ALLOW_LISTING_DRIFT=1: using the discovered list instead of the pin"
    PLAN="$DL_DIR/discovered_files.tsv"
  else
    echo "Refusing to continue; rerun with ALLOW_LISTING_DRIFT=1 to take the new version (then update the pin and manifest)."
    exit 1
  fi
fi
cp "$PLAN" "$DL_DIR/plan.tsv"
planned=$(($(wc -l < "$DL_DIR/plan.tsv") - 1))
planned_bytes=$(awk -F'\t' 'NR>1{s+=$2} END{print s+0}' "$DL_DIR/plan.tsv")
if [[ "$PLAN" == "$PINNED" && ( "$planned" != "$EXPECTED_ZIPS" || "$planned_bytes" != "$EXPECTED_BYTES" ) ]]; then
  echo "pinned plan has $planned zips / $planned_bytes bytes, expected $EXPECTED_ZIPS / $EXPECTED_BYTES"; exit 1
fi
echo "plan: $planned zips, $planned_bytes bytes"

# 3. Fetch zips (resumable), check exact size.
n=0; total=0
while IFS=$'\t' read -r name size _rest; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$ZIP_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    :
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -ge "$size" ]]; then rm -f "$target.part"; fi
    "${CURL_BIG[@]}" -o "$target.part" "$HIST$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
  fi
  n=$((n + 1)); total=$((total + size))
  (( n % 250 == 0 )) && echo "[$(date -Is)] fetched $n zips ($total bytes)"
done < "$DL_DIR/plan.tsv"
echo "zips_present=$n zip_bytes=$total"

# 4. Semantic validation of every zip (CRC, product member, header, station id, field shapes); sha256 inventory.
python3 -I "$SCRIPT_DIR/scripts/validate_zips.py" "$DL_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
