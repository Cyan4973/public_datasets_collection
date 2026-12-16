#!/usr/bin/env bash
# Download the 44 pinned Geofabrik 2026-01-01 regional OSM PBF extracts listed
# in sources.tsv. Each file is checked against its pinned Content-Length and
# the upstream-published MD5, then structurally validated (OSMHeader with
# DenseNodes, a 2026-01-01 replication timestamp, zlib blobs, decodable first
# DenseNodes group). SHA-256 of every accepted file goes to the inventory.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="geofabrik_osm_densenode_latlon_e7_i32"
SOURCES="$RECIPE_DIR/sources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$DOWNLOAD_DIR/download_inventory.tsv"
EXPECTED_FILES=44
EXPECTED_TOTAL=479528965
MAX_TOTAL_BYTES=600000000

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

n_rows="$(tail -n +2 "$SOURCES" | grep -c .)"
[[ "$n_rows" -eq "$EXPECTED_FILES" ]] || { echo "sources.tsv has $n_rows rows, expected $EXPECTED_FILES" >&2; exit 1; }
sum_rows="$(tail -n +2 "$SOURCES" | awk -F'\t' '{s+=$4} END{print s}')"
[[ "$sum_rows" -eq "$EXPECTED_TOTAL" ]] || { echo "sources.tsv size sum $sum_rows != $EXPECTED_TOTAL" >&2; exit 1; }
(( sum_rows <= MAX_TOTAL_BYTES )) || { echo "pinned total exceeds cap" >&2; exit 1; }

file_ok() { # path size md5
  [[ -f "$1" ]] || return 1
  [[ "$(stat -c %s "$1")" == "$2" ]] || return 1
  [[ "$(md5sum "$1" | awk '{print $1}')" == "$3" ]] || return 1
}

printf 'region\tfile\turl\tbytes\tmd5\tsha256\n' > "$INVENTORY.part"
total=0
while IFS=$'\t' read -r region fname url size md5 last_modified; do
  [[ "$region" == "region" ]] && continue
  [[ "$url" == https://download.geofabrik.de/*/"$fname" && "$fname" == *-260101.osm.pbf ]] \
    || { echo "unexpected pinned url $url" >&2; exit 1; }
  dest="$DOWNLOAD_DIR/$fname"
  if file_ok "$dest" "$size" "$md5"; then
    echo "reuse $fname"
  else
    rm -f "$dest"
    if [[ -f "$dest.part" && "$(stat -c %s "$dest.part")" -gt "$size" ]]; then rm -f "$dest.part"; fi
    echo "fetch $url ($size bytes, Last-Modified $last_modified)"
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --user-agent "openzl-public-datasets/1.0" --max-filesize 100000000 \
      -o "$dest.part" "$url"
    got="$(stat -c %s "$dest.part")"
    if [[ "$got" != "$size" ]]; then
      echo "size mismatch for $fname: got $got expected $size" >&2; rm -f "$dest.part"; exit 1
    fi
    gotmd5="$(md5sum "$dest.part" | awk '{print $1}')"
    if [[ "$gotmd5" != "$md5" ]]; then
      echo "md5 mismatch for $fname: got $gotmd5 expected $md5" >&2; rm -f "$dest.part"; exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  total=$((total + size))
  sha="$(sha256sum "$dest" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$region" "$fname" "$url" "$size" "$md5" "$sha" >> "$INVENTORY.part"
done < "$SOURCES"
[[ "$total" -eq "$EXPECTED_TOTAL" ]] || { echo "downloaded total $total != $EXPECTED_TOTAL" >&2; exit 1; }

echo "[$(date -Is)] structural validation"
mapfile -t FILES < <(tail -n +2 "$SOURCES" | cut -f2 | sed "s|^|$DOWNLOAD_DIR/|")
python3 -I "$RECIPE_DIR/scripts/osm_pbf_dense.py" inspect "${FILES[@]}"
mv "$INVENTORY.part" "$INVENTORY"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=${#FILES[@]} bytes=$total"
