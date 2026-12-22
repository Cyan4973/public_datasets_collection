#!/usr/bin/env bash
# Documents how sources.tsv, files.tsv and skipped.tsv were resolved
# (metadata only; not part of the download/build path). Fetches the R2R
# speedlog fileset list, a 64 KB head of every R/V Endeavor Furuno DS-50
# VBW-format fileset (bag-info.txt, file-info.txt and manifest-md5.txt are the
# first tar members) and the Content-Length of every bag, then regenerates the
# selection.
#
#   DATA_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_endeavor_furuno_ds50_doppler_speedlog_water_speed_centiknot_i16"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
UA="openzl-public-datasets-r2r-speedlog-discover/1.0"
mkdir -p "$DISC_DIR/heads"

curl -sS -f --max-time 300 -A "$UA" \
  'https://service.rvdata.us/api/fileset/?device_type=speedlog' -o "$DISC_DIR/speedlog_filesets.json"

python3 -I "$RECIPE_DIR/scripts/discover.py" list --disc-dir "$DISC_DIR" > "$DISC_DIR/candidates.tsv"

: > "$DISC_DIR/bag_sizes.tsv"
while IFS=$'\t' read -r cruise fileset url _depart _arrive _bagged; do
  head_file="$DISC_DIR/heads/$fileset.head.gz"
  [[ -s "$head_file" ]] || curl -sS -L --max-time 120 -A "$UA" -r 0-65535 "$url" -o "$head_file" || true
  hdrs="$(curl -sS -I -L --max-time 120 -A "$UA" -w 'URL_EFFECTIVE=%{url_effective}\n' "$url" || true)"
  final_url="$(printf '%s\n' "$hdrs" | sed -n 's/^URL_EFFECTIVE=//p' | tail -1)"
  length="$(printf '%s\n' "$hdrs" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  printf '%s\t%s\t%s\t%s\n' "$cruise" "$fileset" "$final_url" "$length" >> "$DISC_DIR/bag_sizes.tsv"
done < "$DISC_DIR/candidates.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" select --disc-dir "$DISC_DIR" \
  --sources-out "$DISC_DIR/sources.tsv" --files-out "$DISC_DIR/files.tsv" \
  --skipped-out "$DISC_DIR/skipped.tsv"
echo "wrote $DISC_DIR/{sources,files,skipped}.tsv (compare with the recipe copies)"
