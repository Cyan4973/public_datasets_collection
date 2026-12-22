#!/usr/bin/env bash
# Fetch all 130 pinned Pancreatic-CT-CBCT-SEG RTSTRUCT series (MIM Software)
# from the public TCIA NBIA API.
#
# 1. One getSeries listing call (~113 KB) re-validates every pin: collection,
#    modality, MIM Software vendor/model/version, study UID, one object,
#    FileSize, CC BY 4.0 LicenseURI/LicenseName, CollectionURI.
# 2. One getImage call per series returns a ZIP holding LICENSE + 00000001.dcm
#    (~20% of the DICOM size, ~95 MB total). The server streams the ZIP and
#    ignores Range, so each small ZIP is fetched whole into a .part file with
#    retries, validated (ZIP CRC, exactly LICENSE + one .dcm, the embedded CC BY
#    4.0 LICENSE sentence, DICM preamble, pinned DICOM size, pinned DICOM sha256
#    where the pin has one, RTSTRUCT SOP class, Manufacturer 'MIM Software Inc.',
#    model MIM, the pinned SeriesInstanceUID and version, and a full
#    ContourData parse with count%3, point-count, CLOSED_PLANAR, planarity
#    (residual <= 0.005 mm), near-axial (tilt <= 10 deg) and <=3-decimal DS
#    checks; some 7.1.6 sets lie on ~2 deg oblique planes), and only then renamed into place. Re-runs skip
#    ZIPs that already validate.
# ZIP checksums are not stable (NBIA rebuilds each ZIP with fresh member
# timestamps), so the DICOM payload sha256 is pinned instead; every observed
# DICOM sha256 is written to $DOWNLOAD_DIR/dicom_sha256.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tcia_pancreatic_ct_cbct_seg_mim_rtstruct_contour_x_f64"
BASE_URL="https://services.cancerimagingarchive.net/nbia-api/services/v1"
PINS="$RECIPE_DIR/pinned_series.tsv"
PINS_SHA256="9b5d8c58c667f1390493523da67b98f3f60cb62a080b349fb8e3a21ab568af3f"
EXPECTED_SERIES=130
EXPECTED_DICOM_BYTES=422956282
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
ZIP_DIR="$DOWNLOAD_DIR/zips"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/rtstruct_dicom.py"
UA="openzl-public-datasets-tcia-pancreatic-rtstruct/1.0"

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
  "$BASE_URL/getSeries?Collection=Pancreatic-CT-CBCT-SEG&Modality=RTSTRUCT"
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
        "Collection": "Pancreatic-CT-CBCT-SEG",
        "Modality": "RTSTRUCT",
        "Manufacturer": "MIM Software Inc.",
        "ManufacturerModelName": "MIM",
        "SoftwareVersions": pin["software_versions"],
        "StudyInstanceUID": pin["study_instance_uid"],
        "SeriesDescription": pin["series_description"],
        "ImageCount": 1,
        "FileSize": int(pin["file_size"]),
        "LicenseURI": "https://creativecommons.org/licenses/by/4.0/",
        "CollectionURI": "https://doi.org/10.7937/TCIA.ESHQ-4D90",
    }
    for key, value in expected.items():
        if row.get(key) != value:
            raise SystemExit(f"FATAL: {uid}: live {key}={row.get(key)!r}, expected {value!r}")
    if "Attribution 4.0" not in str(row.get("LicenseName", "")):
        raise SystemExit(f"FATAL: {uid}: license name changed: {row.get('LicenseName')!r}")
extra = sorted(set(live) - {p["series_instance_uid"] for p in pins})
print(f"listing_validation=ok pinned={len(pins)} live_rows={len(rows)} unpinned_live={len(extra)} license=CC-BY-4.0")
PY
mv "$listing.part" "$listing"

sha_out="$DOWNLOAD_DIR/dicom_sha256.tsv"
: > "$sha_out.part"
count=0
total_bytes=0
fetched=0
while IFS=$'\t' read -r -u 3 ordinal study series file_size software description dicom_sha; do
  [ "$ordinal" = "ordinal" ] && continue
  count=$((count + 1))
  final="$ZIP_DIR/${ordinal}_${series}.zip"
  result=""
  if [ -s "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if result="$(python3 "$PARSER" validate-zip "$final" "$series" "$file_size" "$dicom_sha")"; then
      :
    else
      echo "cached ZIP failed validation; refetching ordinal=$ordinal"
      rm -f "$final"
      result=""
    fi
  fi
  if [ -z "$result" ]; then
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
    echo "fetched ordinal=$ordinal zip_bytes=$(stat -c %s "$final") dicom_bytes=$file_size $result"
  fi
  observed_sha="$(printf '%s\n' "$result" | sed -n 's/.*dicom_sha256=\([0-9a-f]\{64\}\).*/\1/p')"
  if [ -z "$observed_sha" ]; then
    echo "FATAL: no DICOM sha256 reported for ordinal=$ordinal" >&2
    exit 1
  fi
  printf '%s\t%s\n' "$series" "$observed_sha" >> "$sha_out.part"
  total_bytes=$((total_bytes + file_size))
done 3< "$PINS"
mv "$sha_out.part" "$sha_out"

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
