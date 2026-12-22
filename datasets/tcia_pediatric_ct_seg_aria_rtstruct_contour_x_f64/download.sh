#!/usr/bin/env bash
# Fetch the 40 pinned Pediatric-CT-SEG RTSTRUCT series (Varian ARIA RTM
# 4.2.7.0) from the public TCIA NBIA API.
#
# 1. One getSeries listing call (~286 KB) re-validates every pin: collection,
#    modality, Varian ARIA RTM 4.2.7.0, one object, StudyInstanceUID, FileSize,
#    CC BY 4.0 LicenseURI/LicenseName, CollectionURI.
# 2. One getImage call per series returns a ZIP holding LICENSE + 00000001.dcm
#    (~25% of the DICOM size, ~200 MB total). The server streams chunked
#    responses and ignores Range, so each ZIP is fetched whole into a .part
#    file (restarted from zero on retry; a resumed append would corrupt it),
#    validated (embedded CC BY 4.0 LICENSE, DICM preamble, pinned DICOM size
#    and, when pinned, DICOM sha256, RTSTRUCT SOP class, Varian / ARIA RTM /
#    4.2.7.0, pinned SeriesInstanceUID, and a full ContourData parse with
#    per-contour divisible-by-3, point-count and planarity checks), and only
#    then renamed. Re-runs skip ZIPs that already validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tcia_pediatric_ct_seg_aria_rtstruct_contour_x_f64"
BASE_URL="https://services.cancerimagingarchive.net/nbia-api/services/v1"
PINS="$RECIPE_DIR/pinned_series.tsv"
PINS_SHA256="8a5968fbe00210307e13743862ae430c6cdcd006a6a36331baee5cfacdefc0ad"
EXPECTED_SERIES=40
EXPECTED_DICOM_BYTES=798089266
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
ZIP_DIR="$DOWNLOAD_DIR/zips"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/rtstruct_dicom.py"
UA="openzl-public-datasets-tcia-pediatric-ct-seg-rtstruct/1.0"

mkdir -p "$ZIP_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

printf '%s  %s\n' "$PINS_SHA256" "$PINS" | sha256sum --check --status || {
  echo "FATAL: pinned_series.tsv checksum changed" >&2
  exit 1
}
python3 "$PARSER" selftest

listing="$DOWNLOAD_DIR/series_rtstruct.json"
rm -f "$listing.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 300 --max-filesize 20000000 --user-agent "$UA" --output "$listing.part" \
  "$BASE_URL/getSeries?Collection=Pediatric-CT-SEG&Modality=RTSTRUCT"
python3 - "$listing.part" "$PINS" <<'PY'
import csv
import json
import sys
from pathlib import Path

rows = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if not isinstance(rows, list):
    raise SystemExit("FATAL: getSeries response is not a JSON list")
live = {}
for row in rows:
    uid = row.get("SeriesInstanceUID")
    if uid in live:
        raise SystemExit(f"FATAL: duplicate listing row {uid}")
    live[uid] = row
with open(sys.argv[2], encoding="utf-8", newline="") as fh:
    pins = list(csv.DictReader(fh, delimiter="\t"))
for pin in pins:
    uid = pin["series_instance_uid"]
    row = live.get(uid)
    if row is None:
        raise SystemExit(f"FATAL: pinned series missing from live listing: {uid}")
    expected = {
        "Collection": "Pediatric-CT-SEG",
        "Modality": "RTSTRUCT",
        "Manufacturer": "Varian Medical Systems",
        "ManufacturerModelName": "ARIA RTM",
        "SoftwareVersions": "4.2.7.0",
        "StudyInstanceUID": pin["study_instance_uid"],
        "ImageCount": 1,
        "FileSize": int(pin["file_size"]),
        "LicenseURI": "https://creativecommons.org/licenses/by/4.0/",
        "CollectionURI": "https://doi.org/10.7937/tcia.x0h0-1706",
    }
    for key, value in expected.items():
        if row.get(key) != value:
            raise SystemExit(f"FATAL: {uid}: live {key}={row.get(key)!r}, expected {value!r}")
    if "Attribution 4.0" not in str(row.get("LicenseName", "")):
        raise SystemExit(f"FATAL: {uid}: license name changed: {row.get('LicenseName')!r}")
print(f"listing_validation=ok pinned={len(pins)} live_rows={len(rows)} license=CC-BY-4.0")
PY
mv "$listing.part" "$listing"

count=0
total_bytes=0
fetched=0
while IFS=$'\t' read -r -u 3 ordinal rank study series file_size dicom_sha; do
  [ "$ordinal" = "ordinal" ] && continue
  count=$((count + 1))
  final="$ZIP_DIR/${ordinal}_${series}.zip"
  if [ -s "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 "$PARSER" validate-zip "$final" "$series" "$file_size" "$dicom_sha" >/dev/null; then
      total_bytes=$((total_bytes + file_size))
      continue
    fi
    echo "cached ZIP failed validation; refetching ordinal=$ordinal"
    rm -f "$final"
  fi
  part="$final.part"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$part"
    if curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((file_size + 65536))" --user-agent "$UA" \
      --output "$part" "$BASE_URL/getImage?SeriesInstanceUID=$series"; then
      if result="$(python3 "$PARSER" validate-zip "$part" "$series" "$file_size" "$dicom_sha")"; then
        ok=1
        break
      fi
      echo "validation failed ordinal=$ordinal attempt=$attempt"
    else
      echo "curl failed ordinal=$ordinal attempt=$attempt"
    fi
    sleep $((attempt * 5))
  done
  if [ "$ok" != "1" ]; then
    rm -f "$part"
    echo "FATAL: could not fetch a valid ZIP for ordinal=$ordinal series=$series" >&2
    exit 1
  fi
  mv "$part" "$final"
  fetched=$((fetched + 1))
  total_bytes=$((total_bytes + file_size))
  echo "fetched ordinal=$ordinal rank=$rank zip_bytes=$(stat -c %s "$final") dicom_bytes=$file_size $result"
done 3< "$PINS"

if [ "$count" != "$EXPECTED_SERIES" ] || [ "$total_bytes" != "$EXPECTED_DICOM_BYTES" ]; then
  echo "FATAL: realized series=$count dicom_bytes=$total_bytes, expected $EXPECTED_SERIES / $EXPECTED_DICOM_BYTES" >&2
  exit 1
fi
extra="$(find "$ZIP_DIR" -maxdepth 1 -type f ! -name '*.zip' | head -5)"
if [ -n "$extra" ]; then
  echo "FATAL: unexpected files in $ZIP_DIR: $extra" >&2
  exit 1
fi
zip_count="$(find "$ZIP_DIR" -maxdepth 1 -type f -name '*.zip' | wc -l)"
if [ "$zip_count" != "$EXPECTED_SERIES" ]; then
  echo "FATAL: $zip_count ZIPs present, expected $EXPECTED_SERIES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID series=$count fetched_this_run=$fetched dicom_bytes=$total_bytes zip_bytes=$(du -sb "$ZIP_DIR" | cut -f1)"
