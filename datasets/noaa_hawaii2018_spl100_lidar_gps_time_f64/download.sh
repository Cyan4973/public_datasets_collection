#!/usr/bin/env bash
# Fetch the 26 pinned Leica SPL100 COPC tiles of NOAA Digital Coast project
# 9635 (511,485,069 bytes) plus the project ISO metadata XML (74,653 bytes).
# Every tile is checked against its pinned size and S3 ETag (multipart
# MD5-of-part-MD5s, recomputed locally) and, once pinned, SHA-256; then every
# tile header is validated (LAS 1.4, compressed PDRF 6, 30-byte records,
# adjusted-standard GPS time, LASzip layered POINT14 v3 variable chunks,
# COPC info VLR with a March 2018 GPS extent, point count = STAC pc:count).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_hawaii2018_spl100_lidar_gps_time_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/copc"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://noaa-nos-coastal-lidar-pds.s3.amazonaws.com"
UA="openzl-public-datasets/1.0 ($DATASET_ID)"
TOOL="$RECIPE_DIR/scripts/spl_gps_time.py"
EXPECTED_TILES=26
EXPECTED_TILE_BYTES=511485069
META_KEY="laz/geoid12b/9635/metadata_2018_big_island.xml"
META_SIZE=74653
META_ETAG="244673fd8cf979fc0f0e919d054f5273"
META_SHA256="a7893eec55cffeb9231dbf514ce0b7b8f1b38e7d57c64147a274678dfc161d0d"

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned tile.
first_key="$(awk -F'\t' 'NR==2 {print $1}' "$RECIPE_DIR/sources.tsv")"
curl -fsSL --max-time 60 --retry 3 --retry-delay 5 -r 0-0 -o /dev/null \
  --user-agent "$UA" "$BASE_URL/$first_key"

etag_ok() {
  python3 -I "$TOOL" etag "$1" "$2"
}

fetch() {
  # fetch <url> <target> <size> <s3-etag> <sha256-or-empty>
  local url="$1" target="$2" size="$3" etag="$4" sha="$5" actual
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]] && etag_ok "$target" "$etag" 2>/dev/null; then
    echo "cache_hit bytes=$size file=$(basename "$target")"
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    echo "fetch bytes=$size url=$url"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) \
      --silent --show-error --user-agent "$UA" -o "$target.part" "$url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size" ]]; then
      echo "size mismatch file=$(basename "$target") expected=$size actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! etag_ok "$target.part" "$etag"; then
      echo "S3 ETag mismatch file=$(basename "$target"); removing partial download" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  actual="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "$sha" && "$actual" != "$sha" ]]; then
    echo "SHA-256 mismatch file=$(basename "$target") expected=$sha actual=$actual" >&2
    exit 1
  fi
  LAST_SHA256="$actual"
}

inventory="$DOWNLOAD_DIR/download_inventory.tsv"
printf 'key\tfilename\tsize_bytes\ts3_etag\tsha256\turl\n' > "$inventory.tmp"

meta_file="$DOWNLOAD_DIR/$(basename "$META_KEY")"
fetch "$BASE_URL/$META_KEY" "$meta_file" "$META_SIZE" "$META_ETAG" "$META_SHA256"
grep -q "Leica SPL 100" "$meta_file" && grep -q '"ldrpulsr" : "50.0"' "$meta_file" || {
  echo "metadata XML does not describe the Leica SPL100 50 kHz project" >&2; exit 1; }
printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$META_KEY" "$(basename "$META_KEY")" "$META_SIZE" \
  "$META_ETAG" "$LAST_SHA256" "$BASE_URL/$META_KEY" >> "$inventory.tmp"

count=0
bytes=0
while IFS=$'\t' read -r key filename size etag _modified _points _gmin _gmax _gavg _t0 _t1 sha; do
  [[ "$key" != "key" ]] || continue
  [[ "$key" == "laz/geoid12b/9635/$filename" && "$filename" == 201803*.copc.laz ]] || {
    echo "bad key $key" >&2; exit 1; }
  [[ "${sha:--}" != "-" ]] || sha=""
  fetch "$BASE_URL/$key" "$TILE_DIR/$filename" "$size" "$etag" "$sha"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$key" "$filename" "$size" "$etag" "$LAST_SHA256" \
    "$BASE_URL/$key" >> "$inventory.tmp"
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"

if [[ "$count" != "$EXPECTED_TILES" || "$bytes" != "$EXPECTED_TILE_BYTES" ]]; then
  echo "unexpected tile set: count=$count bytes=$bytes" >&2
  exit 1
fi
mv "$inventory.tmp" "$inventory"

python3 -I "$TOOL" inspect --download-dir "$TILE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID tiles=$count tile_bytes=$bytes inventory=$inventory"
