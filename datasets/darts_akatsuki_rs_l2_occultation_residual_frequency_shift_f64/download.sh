#!/usr/bin/env bash
# Fetch the five pinned VCO-V-RS-3-OCC-V1.0 volume zips (vcors_1001..1005,
# 176,389,730 bytes in total) from the anonymous ISAS/JAXA DARTS archive.
#
# DARTS answers 'accept-ranges: none' and ignores Range, so curl -C - cannot
# resume: each zip is fetched whole into a fresh .part file with stall limits
# (--speed-limit/--speed-time, no --max-time) and up to 4 attempts. The final
# host data.darts.isas.jaxa.jp is pinned (darts.isas.jaxa.jp 302-redirects to it).
#
# A body is accepted only if it has exactly the pinned Content-Length, starts
# with the zip local-header magic, passes a full CRC test, contains exactly the
# pinned data/l2 products of that volume (products.tsv: 84 .lbl/.tab pairs)
# with labels matching the pinned layout (FILE_RECORDS, station, start/stop,
# column 12 NAME/START_BYTE/BYTES/FORMAT, no fill constant) and tables of
# exactly FILE_RECORDS x 276 bytes, and every selected UDSC64 table parses
# (scripts/akatsuki_rs.py validate --deep). Accepted zips are kept across runs;
# SHA256SUMS is written at the end.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.darts.isas.jaxa.jp/pub/pds3/vco-v-rs-3-occ-v1.0"
UA="openzl-public-datasets-akatsuki-rs-download/1.0"
VOLUMES="$RECIPE_DIR/volumes.tsv"
PRODUCTS="$RECIPE_DIR/products.tsv"
EXPECTED_VOLUMES=5
EXPECTED_BYTES=176389730
MAX_ATTEMPTS=4

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

n="$(awk -F'\t' 'NR>1' "$VOLUMES" | wc -l)"
[[ "$n" = "$EXPECTED_VOLUMES" ]] || { echo "volumes.tsv has $n rows, expected $EXPECTED_VOLUMES" >&2; exit 1; }
b="$(awk -F'\t' 'NR>1{s+=$3} END{print s}' "$VOLUMES")"
[[ "$b" = "$EXPECTED_BYTES" ]] || { echo "volumes.tsv sums to $b bytes, expected $EXPECTED_BYTES" >&2; exit 1; }
np="$(awk -F'\t' 'NR>1' "$PRODUCTS" | wc -l)"
ns="$(awk -F'\t' 'NR>1 && $7==1' "$PRODUCTS" | wc -l)"
[[ "$np" = 84 && "$ns" = 52 ]] || { echo "products.tsv has $np products / $ns selected, expected 84 / 52" >&2; exit 1; }

# Liveness: the dataset directory listing is a few KB (a one-byte Range GET
# would return a whole file here, because DARTS ignores Range).
curl -fsSL --max-time 60 --retry 3 --retry-delay 5 --user-agent "$UA" -o /dev/null "$BASE/"

validate() {  # volume path
  python3 -I -B "$RECIPE_DIR/scripts/akatsuki_rs.py" validate --products "$PRODUCTS" \
    --volume "$1" --zip "$2" --deep
}

while IFS=$'\t' read -r vol url size _lm _etag; do
  [[ "$vol" = volume ]] && continue
  [[ "$url" = "$BASE/$vol.zip" ]] || { echo "unexpected URL for $vol: $url" >&2; exit 1; }
  final="$DOWNLOAD_DIR/$vol.zip"
  part="$final.part"
  if [[ -f "$final" ]]; then
    if [[ "$(stat -c %s "$final")" = "$size" ]] && validate "$vol" "$final"; then
      echo "[$(date -Is)] $vol: present and valid"
      continue
    fi
    echo "[$(date -Is)] $vol: existing file invalid, re-fetching"
    rm -f "$final"
  fi
  ok=0
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -f "$part"
    echo "[$(date -Is)] $vol: attempt $attempt fetching $size bytes"
    if curl --fail --silent --show-error --location \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" -o "$part" "$url"; then
      got="$(stat -c %s "$part")"
      if [[ "$got" != "$size" ]]; then
        echo "[$(date -Is)] $vol: size $got != pinned $size"
      elif validate "$vol" "$part"; then
        mv -f "$part" "$final"
        ok=1
        break
      else
        echo "[$(date -Is)] $vol: payload failed validation"
      fi
    else
      echo "[$(date -Is)] $vol: curl failed"
    fi
    sleep $((attempt * 15))
  done
  rm -f "$part"
  (( ok == 1 )) || { echo "$vol: could not obtain a valid copy after $MAX_ATTEMPTS attempts" >&2; exit 1; }
done < "$VOLUMES"

stray="$(find "$DOWNLOAD_DIR" -type f ! -name 'vcors_100[1-5].zip' ! -name SHA256SUMS | head -5)"
[[ -z "$stray" ]] || { echo "stray files in $DOWNLOAD_DIR: $stray" >&2; exit 1; }
(cd "$DOWNLOAD_DIR" && sha256sum vcors_1001.zip vcors_1002.zip vcors_1003.zip vcors_1004.zip vcors_1005.zip > SHA256SUMS)
cat "$DOWNLOAD_DIR/SHA256SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
