#!/usr/bin/env bash
# Documents how sources.tsv and files.tsv were resolved (metadata only; not
# part of the download/build path). Fetches the R2R gyro fileset list, a 64 KB
# head of both MK-37 filesets of every pinned R/V Endeavor cruise
# (bag-info.txt, file-info.txt and manifest-md5.txt are the first tar
# members) and the Content-Length of every bag, then regenerates the pinned
# selection (the Gyro1 bag of each cruise).
#
#   DATA_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_endeavor_sperry_mk37_gyrocompass_heading_decideg_u16"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
UA="openzl-public-datasets-r2r-gyro-discover/1.0"
mkdir -p "$DISC_DIR/heads"

curl -sS -f --max-time 300 -A "$UA" \
  'https://service.rvdata.us/api/fileset/?device_type=gyro' -o "$DISC_DIR/gyro_filesets.json"

python3 -I "$RECIPE_DIR/scripts/discover.py" list --disc-dir "$DISC_DIR" > "$DISC_DIR/candidates.tsv"

: > "$DISC_DIR/bag_sizes.tsv"
while IFS=$'\t' read -r cruise fileset url _depart _arrive; do
  head_file="$DISC_DIR/heads/$fileset.head.gz"
  [[ -s "$head_file" ]] || curl -sS -L --max-time 120 -A "$UA" -r 0-65535 "$url" -o "$head_file" || true
  hdrs="$(curl -sS -I -L --max-time 120 -A "$UA" -w 'URL_EFFECTIVE=%{url_effective}\n' "$url" || true)"
  final_url="$(printf '%s\n' "$hdrs" | sed -n 's/^URL_EFFECTIVE=//p' | tail -1)"
  length="$(printf '%s\n' "$hdrs" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  printf '%s\t%s\t%s\t%s\n' "$cruise" "$fileset" "$final_url" "$length" >> "$DISC_DIR/bag_sizes.tsv"
done < "$DISC_DIR/candidates.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" select --disc-dir "$DISC_DIR" \
  --sources-out "$DISC_DIR/sources.tsv" --files-out "$DISC_DIR/files.tsv"
echo "wrote $DISC_DIR/sources.tsv and $DISC_DIR/files.tsv (compare with the recipe copies)"
