#!/usr/bin/env bash
# Fetch the GeoTIFF member of every pinned GHS-BUILT-V E2020 1 km tile zip.
#
# Each producer zip holds two members: the tile GeoTIFF first (local header at
# offset 0), then GHSL_Data_Package_2023_light.pdf (~1.42 MB, identical in every
# tile). An HTTP range 0..range_bytes-1 (range_bytes = local-header offset of
# the PDF, read from the zip central directory by discover.sh) returns exactly
# the GeoTIFF local header and deflate stream, so the PDF is never fetched and
# the 156 MB global zip is not used. Partial members resume from their current
# length. Payloads are validated against the pinned central-directory CRC32 and
# sizes, inflated, and their TIFF tags are asserted before the download is
# accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="jrc_ghsl_built_v_e2020_1km_volume_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/tif_members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
COPYRIGHT_URL="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_BUILT_V_GLOBE_R2023A/GHS_BUILT_V_E2020_GLOBE_R2023A_54009_1000/V1-0/copyright.txt"
EXPECTED_TILES=375
EXPECTED_BYTES=98434895

mkdir -p "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# License notice (small; content checked, not hashed: the year range is updated upstream).
curl --globoff -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" \
  -o "$DOWNLOAD_DIR/copyright.txt.part" "$COPYRIGHT_URL"
if ! grep -q "Creative Commons Attribution 4.0 International (CC BY 4.0)" "$DOWNLOAD_DIR/copyright.txt.part"; then
  echo "FATAL: copyright.txt no longer states CC BY 4.0" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/copyright.txt.part" "$DOWNLOAD_DIR/copyright.txt"

count=0
bytes=0
fetched=0
while IFS=$'\t' read -r tile zip_name url zip_bytes etag last_modified tif_member range_bytes tif_csize tif_bytes tif_crc range_sha; do
  [[ "$tile" != "tile" ]] || continue
  target="$MEMBER_DIR/${zip_name%.zip}.tif.zipmember"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$range_bytes" ]]; then
    :
  else
    last=$((range_bytes - 1))
    ok=0
    for attempt in 1 2 3 4 5; do
      have=0
      [[ -f "$target.part" ]] && have="$(stat -c %s "$target.part")"
      if (( have > range_bytes )); then rm -f "$target.part"; have=0; fi
      if (( have < range_bytes )); then
        echo "fetch tile=$tile range=$have-$last attempt=$attempt"
        # Explicit byte range appended to the .part file (resume = continue from
        # the current length); stall-based abort, no wall-clock limit.
        curl --globoff -fsSL --retry 10 --retry-delay 5 --retry-all-errors \
            --speed-limit 1024 --speed-time 120 -A "$UA" \
            -r "$have-$last" "$url" >> "$target.part" || true
      fi
      got="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
      if [[ "$got" == "$range_bytes" ]]; then
        ok=1
        break
      fi
      echo "WARN tile=$tile have $got bytes, expected $range_bytes"
      if (( got > range_bytes )); then rm -f "$target.part"; fi  # server ignored the range
      sleep $((attempt * 5))
    done
    if [[ "$ok" != 1 ]]; then
      echo "FATAL: could not fetch tile=$tile" >&2
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  count=$((count + 1))
  bytes=$((bytes + range_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_TILES" ]] || { echo "FATAL: unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "FATAL: unexpected byte total $bytes" >&2; exit 1; }
echo "members present: $count (fetched this run: $fetched), bytes=$bytes"

# Semantic validation: zip local header name/sizes/CRC32 vs pinned central
# directory, full inflate + CRC32, TIFF/BigTIFF tag assertions (1..1000 x
# 1..1000, BitsPerSample=32, SampleFormat=1, Compression=5, Predictor=1,
# GDAL_NODATA=4294967295, 1000 m pixel scale, Mollweide). Writes the SHA-256
# of every fetched range to downloads/<id>/download_ledger.tsv and enforces
# pinned range_sha256 values when present.
if ! python3 -I "$RECIPE_DIR/scripts/ghsl_built_v.py" check-download \
    --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"; then
  echo "FATAL: semantic validation failed; delete the offending .tif.zipmember and re-run" >&2
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
