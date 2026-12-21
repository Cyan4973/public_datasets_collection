#!/usr/bin/env bash
# Fetch the 15 closed annual ERS zips (2011-2025) published by the Norwegian
# Directorate of Fisheries, plus the publisher's data documentation PDF and
# the dataset page (license evidence). Every zip is validated against the
# central-directory metadata pinned in years.tsv (size, DCA member name,
# compressed/uncompressed size, CRC32), then the DCA member is fully inflated
# and CRC-checked and its CSV header is checked for the expected schema.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fiskeridir_ers_dca_haul_catch_round_weight_kg_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://register.fiskeridir.no/vms-ers/ERS"
PAGE_URL="https://www.fiskeridir.no/statistikk-tall-og-analyse/data-og-statistikk-om-yrkesfiske/apne-data-elektronisk-rapportering-ers"
DOC_URL="$PAGE_URL/_/attachment/download/6ab7e070-28bc-4a9f-bf33-f049a79fd8b4:19ae3e6fda6e8e2439d001771a5e4c41d8ede391/datadokumentasjon-ers-rapport-varnivaa-5-140121.pdf"
DOC_SHA256="2341cf5b70cb5e0b02980e9d4616f46d141c39c2e1a73aac53a88fc46eee0773"
UA="openzl-public-datasets-fiskeridir-ers-dca/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# --- license evidence: dataset page must name NLOD -------------------------
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_page.html.part" "$PAGE_URL"
mv "$DOWNLOAD_DIR/dataset_page.html.part" "$DOWNLOAD_DIR/dataset_page.html"
if ! grep -q "Norsk lisens for offentlige data (NLOD)" "$DOWNLOAD_DIR/dataset_page.html"; then
  echo "FATAL: dataset page no longer states the NLOD license sentence" >&2
  exit 1
fi
echo "license_check=ok (page states: Norsk lisens for offentlige data (NLOD))"

# --- data documentation PDF (pinned) ---------------------------------------
doc="$DOWNLOAD_DIR/datadokumentasjon-ers-rapport-varnivaa-5-140121.pdf"
if [ ! -s "$doc" ] || ! printf '%s  %s\n' "$DOC_SHA256" "$doc" | sha256sum --check --status; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
    --output "$doc.part" "$DOC_URL"
  mv "$doc.part" "$doc"
fi
printf '%s  %s\n' "$DOC_SHA256" "$doc" | sha256sum --check --status || {
  echo "FATAL: documentation PDF SHA-256 mismatch" >&2; exit 1; }
echo "doc_check=ok sha256=$DOC_SHA256"

# --- annual zips -------------------------------------------------------------
tail -n +2 "$RECIPE_DIR/years.tsv" | while IFS=$'\t' read -r year zip_bytes member csize usize crc offset; do
  [ -n "$year" ] || continue
  url="$BASE_URL/elektronisk-rapportering-ers-$year.zip"
  out="$DOWNLOAD_DIR/elektronisk-rapportering-ers-$year.zip"
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" = "$zip_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit year=$year bytes=$zip_bytes"
  else
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
    echo "downloading year=$year url=$url expected_bytes=$zip_bytes"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$out.part" "$url"
    actual="$(stat -c %s "$out.part")"
    if [ "$actual" != "$zip_bytes" ]; then
      echo "FATAL: year=$year size mismatch expected=$zip_bytes actual=$actual (upstream revised? re-pin years.tsv)" >&2
      exit 1
    fi
    mv "$out.part" "$out"
  fi
done

python3 -I "$RECIPE_DIR/scripts/ers_dca.py" validate-download \
  --recipe-dir "$RECIPE_DIR" --download-dir "$DOWNLOAD_DIR"

( cd "$DOWNLOAD_DIR" && sha256sum elektronisk-rapportering-ers-*.zip > SHA256SUMS.local )
echo "local_sha256_manifest=$DOWNLOAD_DIR/SHA256SUMS.local"
# Pinned per-zip SHA-256 (recorded after the first full download, 2026-12-21).
if ! ( cd "$DOWNLOAD_DIR" && sha256sum --check --strict "$RECIPE_DIR/zip_sha256.txt" ); then
  echo "FATAL: zip SHA-256 differs from zip_sha256.txt (upstream revised? re-pin deliberately)" >&2
  exit 1
fi
echo "zip_sha256_check=ok"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
