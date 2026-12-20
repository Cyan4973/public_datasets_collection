#!/usr/bin/env bash
# Fetch the 288 pinned PROSTATEx Siemens Skyra ADC series (one per patient)
# from the public anonymous TCIA NBIA REST API v1.
#
# 1. getSeries?Collection=PROSTATEx (~17 MB JSON) re-validates every pinned
#    row: CC BY 3.0 license, collection DOI, model, description, SeriesNumber,
#    ImageCount and FileSize.
# 2. getImage?SeriesInstanceUID=... returns one zip per series (uncompressed
#    DICOM slices + LICENSE; ~170-290 KB). The server ignores Range requests
#    and builds the zip on the fly (member timestamps change per request), so
#    each zip is fetched whole into a .part file, fully validated (zip CRCs,
#    LICENSE text, DICOM count == ImageCount, DICOM bytes == FileSize, pixel
#    schema, geometry) and only then renamed into place.
# 3. download_inventory.json records the SHA-256 of every DICOM member; a
#    re-run fails if an existing inventory disagrees. build/verify enforce it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tcia_prostatex_dwi_adc_map_u16"
BASE_URL="https://services.cancerimagingarchive.net/nbia-api/services/v1"
PINS="$RECIPE_DIR/pinned_series.tsv"
PINS_SHA256="e24490876f9fc7b09e2e55f7df19602fb7122ded6b5f494c22b5aa9bb30c467d"
EXPECTED_SERIES=288
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
IMAGE_DIR="$DOWNLOAD_DIR/images"
META_DIR="$DOWNLOAD_DIR/metadata"
LISTING="$META_DIR/getSeries_PROSTATEx.json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/adc_dicom.py"
UA="openzl-public-datasets-tcia-prostatex-adc/1.0"

mkdir -p "$IMAGE_DIR" "$META_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

printf '%s  %s\n' "$PINS_SHA256" "$PINS" | sha256sum --check --status || {
  echo "FATAL: pinned_series.tsv checksum changed" >&2
  exit 1
}
python3 -I "$PARSER" selftest

# ---- 1. collection listing -------------------------------------------------
if [ ! -s "$LISTING" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$LISTING.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize 100000000 \
    --user-agent "$UA" --output "$LISTING.part" \
    "$BASE_URL/getSeries?Collection=PROSTATEx"
  mv "$LISTING.part" "$LISTING"
fi
python3 -I - "$LISTING" "$PINS" <<'PY'
import csv
import json
import sys

listing_path, pins_path = sys.argv[1:3]
rows = json.load(open(listing_path, encoding="utf-8"))
if not isinstance(rows, list) or len(rows) < 18000:
    raise SystemExit(f"FATAL: PROSTATEx listing is not the expected JSON array ({type(rows).__name__})")
by_uid = {r.get("SeriesInstanceUID"): r for r in rows}
pins = list(csv.DictReader(open(pins_path, encoding="utf-8", newline=""), delimiter="\t"))
for pin in pins:
    row = by_uid.get(pin["series_instance_uid"])
    if row is None:
        raise SystemExit(f"FATAL: pinned series missing from listing: {pin['series_instance_uid']}")
    expected = {
        "Collection": "PROSTATEx",
        "Modality": "MR",
        "Manufacturer": "SIEMENS",
        "ManufacturerModelName": "Skyra",
        "SoftwareVersions": "syngo MR D11",
        "ProtocolName": "ep2d_diff_tra",
        "PatientID": pin["patient_id"],
        "StudyInstanceUID": pin["study_instance_uid"],
        "SeriesDescription": pin["series_description"],
        "SeriesNumber": int(pin["series_number"]),
        "ImageCount": int(pin["image_count"]),
        "FileSize": int(pin["file_size"]),
        "LicenseURI": "http://creativecommons.org/licenses/by/3.0/",
        "CollectionURI": "https://doi.org/10.7937/K9TCIA.2017.MURS5CL",
    }
    for key, value in expected.items():
        if row.get(key) != value:
            raise SystemExit(f"FATAL: {pin['series_instance_uid']}: listing {key}={row.get(key)!r}, expected {value!r}")
    if "Attribution 3.0" not in str(row.get("LicenseName", "")):
        raise SystemExit(f"FATAL: license name changed: {row.get('LicenseName')!r}")
print(f"listing ok series={len(rows)} pinned_rows_validated={len(pins)}")
PY

# ---- 2. per-series zips ----------------------------------------------------
count=0
fetched=0
while IFS=$'\t' read -r -u 3 ordinal patient study series series_number description image_count file_size; do
  [ "$ordinal" = "ordinal" ] && continue
  count=$((count + 1))
  label="$(printf '%03d' "$ordinal")"
  final="$IMAGE_DIR/${label}_${series}.zip"
  if [ -s "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$PARSER" validate-zip --pins "$PINS" --series "$series" --file "$final" >/dev/null; then
      continue
    fi
    echo "cached zip failed validation; refetching ordinal=$label"
    rm -f "$final"
  fi
  part="$final.part"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$part"
    if curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((file_size + 1048576))" --user-agent "$UA" \
      --output "$part" "$BASE_URL/getImage?SeriesInstanceUID=$series"; then
      if python3 -I "$PARSER" validate-zip --pins "$PINS" --series "$series" --file "$part"; then
        ok=1
        break
      fi
      echo "invalid payload ordinal=$label attempt=$attempt"
    else
      echo "curl failed ordinal=$label attempt=$attempt"
    fi
    sleep $((attempt * 5))
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch a valid zip for ordinal=$label series=$series" >&2
    exit 1
  fi
  mv "$part" "$final"
  fetched=$((fetched + 1))
  echo "fetched ordinal=$label patient=$patient bytes=$(stat -c %s "$final")"
done 3< "$PINS"

if [ "$count" != "$EXPECTED_SERIES" ]; then
  echo "FATAL: pinned rows=$count, expected $EXPECTED_SERIES" >&2
  exit 1
fi

# ---- 3. inventory ----------------------------------------------------------
python3 -I "$PARSER" inventory --pins "$PINS" --image-dir "$IMAGE_DIR" --out "$DOWNLOAD_DIR/download_inventory.json"
echo "[$(date -Is)] download done dataset=$DATASET_ID series=$count newly_fetched=$fetched zip_bytes=$(du -sb "$IMAGE_DIR" | cut -f1)"
