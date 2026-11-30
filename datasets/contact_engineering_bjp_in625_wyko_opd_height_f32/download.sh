#!/usr/bin/env bash
# Fetch the 72 pinned Bruker Contour GT-I .OPD maps of the CC BY 4.0
# contact.engineering "BJP Inconel 625" publications 207-214.
# The datafile URLs are signed S3 links that the API regenerates on every
# call, so this script re-queries the public API for them at run time and
# pins topography ids, datafile ids, filenames, sizes and MD5 (S3 ETag)
# instead of URLs (see sources.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="contact_engineering_bjp_in625_wyko_opd_height_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
API_DIR="$DOWNLOAD_DIR/api"
OPD_DIR="$DOWNLOAD_DIR/opd"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-contact-engineering-download/1.0"
API="https://contact.engineering"

mkdir -p "$API_DIR" "$OPD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_json() {
  local url="$1" out="$2"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" -H 'Accept: application/json' \
    --output "$out.part" "$url"
  python3 -I -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$out.part"
  mv "$out.part" "$out"
}

# Publication and surface records (license and fresh signed URLs).
for pub in 207 208 209 210 211 212 213 214; do
  surface=$((pub + 3700))
  fetch_json "$API/go/publication/$pub/" "$API_DIR/publication_$pub.json"
  fetch_json "$API/manager/api/surface/$surface/" "$API_DIR/surface_$surface.json"
done

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
python3 -I "$RECIPE_DIR/scripts/opd.py" resolve \
  --sources "$RECIPE_DIR/sources.tsv" --api-dir "$API_DIR" --plan "$PLAN"

count=0
total=0
while IFS=$'\t' read -r topo name size md5 url; do
  [[ "$topo" != "topography_id" ]] || continue
  target="$OPD_DIR/$name"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" = "$md5" ]]; then
    echo "cache_hit topography=$topo file=$name"
  else
    rm -f "$target"
    if [[ -s "$target.part" && "$(stat -c %s "$target.part")" -gt "$size" ]]; then
      rm -f "$target.part"
    fi
    if [[ -s "$target.part" && "$(stat -c %s "$target.part")" = "$size" ]]; then
      echo "complete_part topography=$topo file=$name"
    else
      echo "fetch topography=$topo bytes=$size file=$name"
      curl --globoff --fail --silent --show-error --location \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url"
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size" ]]; then
      echo "size mismatch topography=$topo expected=$size actual=$actual" >&2
      exit 1
    fi
    got_md5="$(md5sum "$target.part" | awk '{print $1}')"
    if [[ "$got_md5" != "$md5" ]]; then
      echo "md5 mismatch topography=$topo expected=$md5 actual=$got_md5" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  # Semantic payload check: OPD directory, 1280x960 float32 Raw block,
  # only the 0x7f000000 invalid sentinel, <=50% invalid, non-degenerate.
  python3 -I "$RECIPE_DIR/scripts/opd.py" check "$target"
  count=$((count + 1))
  total=$((total + size))
done < "$PLAN"

[[ "$count" = 72 ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" = 444313037 ]] || { echo "unexpected total bytes $total" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
