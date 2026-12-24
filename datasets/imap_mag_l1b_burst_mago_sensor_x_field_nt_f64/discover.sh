#!/usr/bin/env bash
# Authoring-time helper (metadata only): query the IMAP SDC for all MAG L1B
# burst-mago files, keep the highest version per day inside the 64 vectors/s
# window 2026-02-01..2026-10-31, keep every 16th day (scripts/discover.py),
# then capture size / S3 ETag / Last-Modified of each selected file with a
# one-byte range GET through the /download redirect, and regenerate
# sources.tsv. download.sh does NOT run this; it uses the pinned sources.tsv.
# Usage: bash discover.sh [OUT]   (WORK=<dir> overrides the scratch directory)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imap_mag_l1b_burst_mago_sensor_x_field_nt_f64"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="${WORK:-$DATA_ROOT/logs/$DATASET_ID/discover}"
API="https://api.imap-mission.com"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
curl --fail --silent --show-error --max-time 120 --retry 5 \
  -o "$WORK/query.json" "$API/query?instrument=mag&data_level=l1b&descriptor=burst-mago" < /dev/null
python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK/query.json" > "$WORK/selected.tsv"
: > "$WORK/headers.tsv"
while IFS=$'\t' read -r day path _version; do
  hdrs="$(curl --fail --silent --show-error --location --range 0-0 --max-time 60 --retry 3 \
    --dump-header - --output /dev/null "$API/download/$path" < /dev/null | tr -d '\r')"
  size="$(printf '%s\n' "$hdrs" | grep -i '^content-range:' | tail -1 | sed 's#.*/##')"
  etag="$(printf '%s\n' "$hdrs" | grep -i '^etag:' | tail -1 | sed 's/^[^:]*: *//; s/"//g')"
  lm="$(printf '%s\n' "$hdrs" | grep -i '^last-modified:' | tail -1 | sed 's/^[^:]*: *//')"
  printf '%s\t%s\t%s\t%s\n' "$day" "$size" "$etag" "$lm" >> "$WORK/headers.tsv"
done < "$WORK/selected.tsv"
python3 -I "$RECIPE_DIR/scripts/discover.py" finalize "$WORK/selected.tsv" "$WORK/headers.tsv" "$OUT"
sha256sum "$OUT"
