#!/usr/bin/env bash
# Authoring-time helper (metadata only): query the IMAP SDC for all GLOWS L1A
# histogram (hist) files, keep the highest v001 minor version per repointing,
# keep the science-HV pointings (repointing >= 128) and every 3rd of them
# starting at index 1 (scripts/discover.py), then capture size / S3 ETag /
# Last-Modified of each selected file with a paced one-byte range GET through
# the /download redirect, and regenerate sources.tsv. download.sh does NOT run
# this; it uses the pinned sources.tsv.
# Usage: bash discover.sh [OUT]   (WORK=<dir> overrides the scratch directory)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imap_glows_l1a_spin_angle_lyman_alpha_histogram_counts_u8"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
WORK="${WORK:-$DATA_ROOT/logs/$DATASET_ID/discover}"
API="https://api.imap-mission.com"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$WORK"
ok=0
for attempt in 1 2 3 4 5 6; do
  if curl --fail --silent --show-error --max-time 120 \
       -o "$WORK/query.json" "$API/query?instrument=glows&data_level=l1a&descriptor=hist" < /dev/null \
     && python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); assert isinstance(d, list) and d' "$WORK/query.json"; then
    ok=1; break
  fi
  echo "query attempt $attempt failed or returned non-JSON; sleeping" >&2
  sleep $((attempt * 10))
done
[ "$ok" = 1 ] || { echo "query failed" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/discover.py" select "$WORK/query.json" > "$WORK/selected.tsv"
: > "$WORK/headers.tsv"
while IFS=$'\t' read -r rp _day path _version; do
  sleep 2
  hdrs="$(curl --fail --silent --show-error --location --range 0-0 --max-time 60 --retry 5 --retry-delay 5 \
    --dump-header - --output /dev/null "$API/download/$path" < /dev/null | tr -d '\r')"
  size="$(printf '%s\n' "$hdrs" | grep -i '^content-range:' | tail -1 | sed 's#.*/##')"
  etag="$(printf '%s\n' "$hdrs" | grep -i '^etag:' | tail -1 | sed 's/^[^:]*: *//; s/"//g')"
  lm="$(printf '%s\n' "$hdrs" | grep -i '^last-modified:' | tail -1 | sed 's/^[^:]*: *//')"
  printf '%s\t%s\t%s\t%s\n' "$rp" "$size" "$etag" "$lm" >> "$WORK/headers.tsv"
done < "$WORK/selected.tsv"
python3 -I "$RECIPE_DIR/scripts/discover.py" finalize "$WORK/selected.tsv" "$WORK/headers.tsv" "$OUT"
sha256sum "$OUT"
