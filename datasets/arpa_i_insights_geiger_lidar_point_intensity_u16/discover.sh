#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run by the author on 2026-12-21).
# Not part of the download/build path: download.sh reads the pinned sources.tsv.
# Network use: 89 anonymous S3 ListObjectsV2 pages of the 17 sorties' L3_laz/
# prefixes (~34 MB of XML) plus byte-range GETs of the header, chunk table and
# five LASzip chunks of each selected tile (~1-2 MB per tile) for the decode
# probe. No complete tile is downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="arpa_i_insights_geiger_lidar_point_intensity_u16"
DISC="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET="https://arpa-i-insights.s3.us-west-2.amazonaws.com/"
SORTIES="DRCOG FrontRange I15South I25N I25S2 I70A I70BC I70D I70E I70F I70G I70H I70I I80East I80P1 I80P2 SLC"
mkdir -p "$DISC/pages" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

# The 17 sortie prefixes under lidar/v1/data/ (delimiter listing, 2026-12-21).
curl -fsS --max-time 120 --retry 5 -o "$DISC/sorties.xml" \
  "${BUCKET}?list-type=2&delimiter=/&prefix=lidar/v1/data/"
found="$(grep -o '<Prefix>lidar/v1/data/[^<]*/' "$DISC/sorties.xml" | sed 's#<Prefix>lidar/v1/data/##; s#/$##' | sort | tr '\n' ' ')"
echo "sorties: $found"

rm -f "$DISC"/pages/*.xml
for s in $SORTIES; do
  tok=""; i=0
  while :; do
    i=$((i + 1))
    page="$DISC/pages/${s}_$(printf %04d "$i").xml"
    args=(-G "$BUCKET" --data-urlencode "list-type=2" --data-urlencode "prefix=lidar/v1/data/$s/Dissemination/L3_laz/")
    [[ -z "$tok" ]] || args+=(--data-urlencode "continuation-token=$tok")
    curl -fsS --max-time 120 --retry 5 -o "$page" "${args[@]}"
    tok="$(grep -o '<NextContinuationToken>[^<]*' "$page" | sed 's/<NextContinuationToken>//' || true)"
    [[ -n "$tok" ]] || break
  done
  echo "$s listing_pages=$i"
done

# 2026-12-21: no tile needed excluding (68/68 probed OK); failed tiles would be
# passed here as --exclude <sortie>/<name>.copc.laz and documented in README.
python3 -I -B "$RECIPE_DIR/scripts/select_tiles.py" "$DISC/pages" "$DISC/selected.tsv"
python3 -I -B "$RECIPE_DIR/scripts/probe_decode.py" "$DISC/selected.tsv" "$DISC/probe_work" \
  "$REPO_ROOT/tools/laz" "$DISC/sources.tsv" "$DISC/probe.tsv" --jobs "${JOBS:-16}"

if cmp -s "$DISC/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "sources.tsv reproduced exactly"
else
  echo "selection differs from the pinned sources.tsv (upstream changed?)"
  diff "$RECIPE_DIR/sources.tsv" "$DISC/sources.tsv" | head -20 || true
fi
echo "[$(date -Is)] discover done"
