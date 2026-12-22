#!/usr/bin/env bash
# Documents how sources.tsv, files.tsv and skipped.tsv were resolved
# (metadata only; not part of the download/build path). Fetches the R2R
# singlebeam fileset list, a 64 KB head of every R/V Endeavor Knudsen 320B/R
# $PKEL-format (100171) fileset (bag-info.txt, file-info.txt and manifest-md5.txt are the
# first tar members) and the Content-Length of every bag, then regenerates the
# selection.
#
#   DATA_DIR=/tmp/somewhere bash discover.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="r2r_endeavor_knudsen320br_singlebeam_water_depth_cm_u16"
DISC_DIR="$DATA_ROOT/discovery/$DATASET_ID"
UA="openzl-public-datasets-r2r-singlebeam-discover/1.0"
mkdir -p "$DISC_DIR/heads"

curl -sS -f --max-time 300 -A "$UA" \
  'https://service.rvdata.us/api/fileset/?device_type=singlebeam' -o "$DISC_DIR/singlebeam_filesets.json"

python3 -I "$RECIPE_DIR/scripts/discover.py" list --disc-dir "$DISC_DIR" > "$DISC_DIR/candidates.tsv"

: > "$DISC_DIR/bag_sizes.tsv"
while IFS=$'\t' read -r cruise fileset url _depart _arrive _bagged; do
  head_file="$DISC_DIR/heads/$fileset.head.gz"
  # The service intermittently answers 200 "ERROR: file not readable"; retry
  # until the head is a gzip stream (or give up after 5 tries).
  for _try in 1 2 3 4 5; do
    if [[ -s "$head_file" ]] && [[ "$(head -c 2 "$head_file" | od -An -tx1 | tr -d ' ')" == "1f8b" ]]; then break; fi
    curl -sS -L --max-time 120 -A "$UA" -r 0-65535 "$url" -o "$head_file" || true
    sleep 2
  done
  hdrs="$(curl -sS -I -L --max-time 120 -A "$UA" -w 'URL_EFFECTIVE=%{url_effective}\n' "$url" || true)"
  final_url="$(printf '%s\n' "$hdrs" | sed -n 's/^URL_EFFECTIVE=//p' | tail -1)"
  length="$(printf '%s\n' "$hdrs" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  printf '%s\t%s\t%s\t%s\n' "$cruise" "$fileset" "$final_url" "$length" >> "$DISC_DIR/bag_sizes.tsv"
done < "$DISC_DIR/candidates.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" select --disc-dir "$DISC_DIR" \
  --sources-out "$DISC_DIR/sources.tsv" --files-out "$DISC_DIR/files.tsv" \
  --skipped-out "$DISC_DIR/skipped.tsv"
echo "wrote $DISC_DIR/{sources,files,skipped}.tsv (compare with the recipe copies)"
