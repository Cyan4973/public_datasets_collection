#!/usr/bin/env bash
# Fetch the 1,000 pinned NOAA NCEI ASOS 5-minute (DSI 6401) station-month files
# listed in sources.tsv (250 stations x 2024-01/04/07/10, 1,168,600,150 bytes)
# plus the DSI 6401 documentation and the NCEI ISO metadata record C00418.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_asos_5min_metar_lowest_cloud_base_hft_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
UA="openzl-public-datasets-asos-5min/1.0"
DOC_URL="https://www.ncei.noaa.gov/data/automated-surface-observing-system-five-minute/doc/asos-5min_documentation.pdf"
DOC_SHA256="34abd8715a484e0f98be8983ad497b3e5dcf932b2b4756506fa12c8d6c3ac86e"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncdc:C00418/xml"
EXPECTED_FILES=1000
EXPECTED_TOTAL_BYTES=1168600150

mkdir -p "$DOWNLOAD_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# --- documentation and license metadata (small) ---------------------------
doc="$DOWNLOAD_DIR/docs/asos-5min_documentation.pdf"
if [ ! -s "$doc" ]; then
  curl -fsS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
    --user-agent "$UA" -o "$doc.part" "$DOC_URL"
  mv "$doc.part" "$doc"
fi
printf '%s  %s\n' "$DOC_SHA256" "$doc" | sha256sum --check --status || {
  echo "FATAL: DSI 6401 documentation SHA-256 mismatch" >&2; exit 1; }

iso="$DOWNLOAD_DIR/docs/gov.noaa.ncdc_C00418.xml"
curl -fsS -L --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
  --user-agent "$UA" -o "$iso.part" "$ISO_URL"
mv "$iso.part" "$iso"
for pattern in "DSI 6401" "5-Minute Surface Weather Observations" "Cite as: NOAA National Weather Service"; do
  grep -q "$pattern" "$iso" || { echo "FATAL: ISO record lacks expected text: $pattern" >&2; exit 1; }
done
echo "docs_ok doc_sha256=$DOC_SHA256 iso_bytes=$(wc -c < "$iso" | tr -d ' ')"

# --- pinned list sanity ------------------------------------------------------
pinned_files="$(awk -F'\t' 'NR>1' "$SOURCES" | wc -l | tr -d ' ')"
pinned_total="$(awk -F'\t' 'NR>1 {s+=$4} END {printf "%d", s}' "$SOURCES")"
if [ "$pinned_files" != "$EXPECTED_FILES" ] || [ "$pinned_total" != "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: sources.tsv has $pinned_files files / $pinned_total bytes, expected $EXPECTED_FILES / $EXPECTED_TOTAL_BYTES" >&2
  exit 1
fi

# --- liveness check ----------------------------------------------------------
first_url="$(awk -F'\t' 'NR==2 {print $6}' "$SOURCES")"
curl -fsS -L -r 0-0 --max-time 60 --user-agent "$UA" -o /dev/null "$first_url" || {
  echo "FATAL: liveness range GET failed for $first_url" >&2; exit 1; }

# --- station-month files -----------------------------------------------------
n=0; fetched=0; cached=0
while IFS=$'\t' read -r station month filename size_bytes last_modified url; do
  [ "$station" = "station" ] && continue
  n=$((n + 1))
  out_dir="$DOWNLOAD_DIR/$month"
  out="$out_dir/$filename"
  mkdir -p "$out_dir"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size_bytes" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size_bytes" ]; then
    rm -f "$out.part"
  fi
  if [ ! -f "$out.part" ] || [ "$(stat -c %s "$out.part")" != "$size_bytes" ]; then
    curl -fsS -L -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" -o "$out.part" "$url"
  fi
  got="$(stat -c %s "$out.part")"
  if [ "$got" != "$size_bytes" ]; then
    echo "FATAL: $filename size $got != pinned $size_bytes (NCEI may have republished; rerun discover.sh)" >&2
    exit 1
  fi
  mv "$out.part" "$out"
  fetched=$((fetched + 1))
  if [ $((n % 50)) -eq 0 ]; then echo "progress files=$n fetched=$fetched cached=$cached"; fi
done < "$SOURCES"
echo "files=$n fetched=$fetched cached=$cached"

# --- semantic validation -------------------------------------------------------
python3 -I "$RECIPE_DIR/scripts/asos5.py" validate --sources "$SOURCES" \
  --download-dir "$DOWNLOAD_DIR" --delete-invalid > "$LOG_DIR/validate.latest.log"
tail -n 1 "$LOG_DIR/validate.latest.log"
actual_total="$(find "$DOWNLOAD_DIR" -name 'asos-5min-*.dat' -printf '%s\n' | awk '{s+=$1} END {printf "%d", s}')"
if [ "$actual_total" != "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: downloaded total $actual_total != $EXPECTED_TOTAL_BYTES" >&2; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID total_bytes=$actual_total"
