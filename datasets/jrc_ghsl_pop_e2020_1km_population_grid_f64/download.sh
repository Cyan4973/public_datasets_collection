#!/usr/bin/env bash
# Fetch the GeoTIFF member of each pinned GHS-POP E2020 1 km tile zip.
#
# Each producer zip stores the tile GeoTIFF first (local header at offset 0),
# followed by a 1.42 MB PDF and a 134 KB XLSX that are identical in every
# tile. An HTTP range 0..range_bytes-1 (range_bytes = local-header offset of
# the second member, read from the zip central directory) returns exactly the
# GeoTIFF local header and deflate stream. Payloads are validated against the
# pinned central-directory CRC32 and sizes, inflated, and their TIFF tags are
# asserted before the download is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="jrc_ghsl_pop_e2020_1km_population_grid_f64"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/tif_members"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
COPYRIGHT_URL="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E2020_GLOBE_R2023A_54009_1000/V1-0/copyright.txt"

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
while IFS=$'\t' read -r tile zip_name url zip_bytes etag last_modified tif_member range_bytes tif_csize tif_bytes tif_crc range_sha; do
  [[ "$tile" != "tile" ]] || continue
  target="$MEMBER_DIR/${zip_name%.zip}.tif.zipmember"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$range_bytes" ]]; then
    echo "cache_hit tile=$tile bytes=$range_bytes"
  else
    last=$((range_bytes - 1))
    ok=0
    for attempt in 1 2 3 4 5; do
      echo "fetch tile=$tile range=0-$last attempt=$attempt"
      rm -f "$target.part"
      if curl --globoff -fsSL --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -A "$UA" \
          -r "0-$last" -o "$target.part" "$url"; then
        got="$(stat -c %s "$target.part")"
        if [[ "$got" == "$range_bytes" ]]; then
          ok=1
          break
        fi
        echo "WARN tile=$tile got $got bytes, expected $range_bytes (range ignored or truncated)"
      fi
      sleep $((attempt * 5))
    done
    if [[ "$ok" != 1 ]]; then
      echo "FATAL: could not fetch tile=$tile" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  count=$((count + 1))
  bytes=$((bytes + range_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == 80 ]] || { echo "FATAL: unexpected tile count $count" >&2; exit 1; }
[[ "$bytes" == 172511801 ]] || { echo "FATAL: unexpected byte total $bytes" >&2; exit 1; }

# Semantic validation: zip local header name/sizes/CRC32 vs pinned central
# directory, full inflate + CRC32, TIFF/BigTIFF tag assertions
# (1000x1000, BitsPerSample=64, SampleFormat=3, Compression=5, Predictor=1,
# GDAL_NODATA=-200, 1000 m pixel scale). Also records range SHA-256s.
python3 -I "$RECIPE_DIR/scripts/ghsl_pop.py" check-download \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count bytes=$bytes"
