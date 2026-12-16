#!/usr/bin/env bash
# Download the three pinned Geomorpho90m 3-arcsec geomorphon ("geom") block
# archives (30x30 degrees each, up to 36 tiles of 5x5 degrees) from the
# OpenTopography Community DataSpace bucket OTDS.012020.4326.1:
#   geom_90M_n30e060.tar.gz  (30-60N, 60-90E;  Pamir, Tien Shan, Tarim, Kazakh steppe)
#   geom_90M_n30e090.tar.gz  (30-60N, 90-120E; eastern Tibet, Sichuan, Mongolia, Baikal)
#   geom_90M_n30w120.tar.gz  (30-60N, 120-90W; Basin and Range, Rockies, Great Plains)
# Each archive is fetched with resumable curl into a .part file and must match
# the pinned byte size (the bucket's ETags are all zeros, so no server-side
# checksum exists) and, once pinned, the SHA-256. Its contents are then checked
# by scripts/geom.py check-tar: gzip CRC, tar member names inside the block,
# every member a 6000x6000 uint8 Deflate GeoTIFF (Predictor 1, GDAL_NODATA '0',
# 1/1200-degree pixel scale, tie point matching the tile name), and every
# decoded cell in 0..10. An archive that fails the content check is set aside
# as <name>.invalid (re-checked, not re-downloaded, on the next run) and the
# script fails. SHA-256 of every accepted archive goes to download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="opentopography_geomorpho90m_geomorphon_landform_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
CHECKER="$RECIPE_DIR/scripts/geom.py"
BASE_URL="https://opentopography.s3.sdsc.edu/dataspace/OTDS.012020.4326.1/raster/geom"
UA="openzl-public-datasets-geomorpho90m-download/1.0"
EXPECTED_BYTES=812627615

# block  size_bytes  sha256 (pinned from the first accepted download, 2026-12-16)
PINS="n30e060 224589551 dbe75229abee671fe22f3ead0d0d4f93b90d311bd3319c6bc8b1d718a0a2bd51
n30e090 300084475 4d5e4d06a0588a26479f1eff2cf0da897119f564faadd58ac6eaeda1f7b09be6
n30w120 287953589 5dd5dc8c65bc1b9ad839b5f1b2f606d6bc71466aa8f1e58d2c96d0179681129a"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$CHECKER" selftest

# Liveness: one-byte range GET on the first pinned object.
code="$(curl --silent --show-error --location --range 0-0 --max-time 60 \
  --retry 5 --retry-delay 5 --user-agent "$UA" --output /dev/null --write-out '%{http_code}' \
  "$BASE_URL/geom_90M_n30e060.tar.gz")"
[[ "$code" = "206" || "$code" = "200" ]] || { echo "liveness check failed http=$code" >&2; exit 1; }
echo "liveness ok http=$code"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'block\tfilename\tsize_bytes\tsha256\turl\n' > "$plan.tmp"
total=0
while read -r block size sha256pin; do
  [[ -n "$block" ]] || continue
  fname="geom_90M_${block}.tar.gz"
  url="$BASE_URL/$fname"
  target="$DOWNLOAD_DIR/$fname"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" = "$size" ]]; then
    echo "block=$block already present (size ok); re-validating"
    mv "$target" "$part"
  elif [[ -f "$target.invalid" && "$(stat -c %s "$target.invalid")" = "$size" ]]; then
    echo "block=$block re-checking previously rejected archive"
    mv "$target.invalid" "$part"
  fi
  rm -f "$target" "$target.invalid"
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
  for attempt in 1 2 3 4 5; do
    have=0; [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    (( have == size )) && break
    echo "block=$block fetching attempt=$attempt resume_from=$have"
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 400000000 \
      --user-agent "$UA" --output "$part" "$url" \
      || { echo "curl failed block=$block attempt=$attempt" >&2; sleep 5; }
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then
      echo "oversized partial for block=$block; discarding" >&2; rm -f "$part"
    fi
  done
  got="$(stat -c %s "$part" 2>/dev/null || echo 0)"
  [[ "$got" = "$size" ]] || { echo "size mismatch block=$block got=$got want=$size" >&2; exit 1; }
  sha256="$(sha256sum "$part" | awk '{print $1}')"
  if [[ "$sha256pin" != "-" && "$sha256" != "$sha256pin" ]]; then
    echo "sha256 mismatch block=$block got=$sha256 want=$sha256pin" >&2
    mv "$part" "$target.invalid"; exit 1
  fi
  if ! python3 -I "$CHECKER" check-tar "$part" "$block"; then
    echo "content check failed block=$block; kept as $target.invalid" >&2
    mv "$part" "$target.invalid"; exit 1
  fi
  mv "$part" "$target"
  echo "block=$block ok bytes=$size sha256=$sha256"
  printf '%s\t%s\t%s\t%s\t%s\n' "$block" "$fname" "$size" "$sha256" "$url" >> "$plan.tmp"
  total=$((total + size))
done <<< "$PINS"

[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total (want $EXPECTED_BYTES)" >&2; exit 1; }
stray="$(find "$DOWNLOAD_DIR" -maxdepth 1 -type f ! -name 'geom_90M_*.tar.gz' ! -name 'download_plan.tsv*' | wc -l)"
[[ "$stray" = "0" ]] || { echo "unexpected extra files in $DOWNLOAD_DIR" >&2; exit 1; }
mv "$plan.tmp" "$plan"
cat "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=3 bytes=$total"
