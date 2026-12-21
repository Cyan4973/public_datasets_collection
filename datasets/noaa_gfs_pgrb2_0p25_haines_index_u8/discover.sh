#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For every day of the pinned grid (every 10th day from 2021-04-01 to 2025-12-31,
# 174 days), fetch the GFS 0.25-degree t00z f024 pgrb2 .idx (~41 KB) from the public
# NODD bucket and print a plan row with the byte offset and length of the single
# HINDEX message (matched by parameter name; level label not relied on; length =
# next idx offset - offset). A day whose .idx returns HTTP 404 is printed as a
# 'missing' row (dropped, never substituted). The sha256 column holds '-' until the
# message has been fetched once; it is then pinned from the realized download
# (downloads/<id>/messages.tsv).
# All 174 sha256 values in scripts/plan.tsv were pinned this way on 2026-12-21.
# Requests are paced (1 s) because S3 answers bursts from some networks with SlowDown.
# scripts/plan.tsv was produced by this script on 2026-12-21.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARSER="$RECIPE_DIR/scripts/gfs_hindex_grib2.py"
BASE="https://noaa-gfs-bdp-pds.s3.amazonaws.com"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

printf 'date\toffset\tlength\tsha256\n'
for ymd in $(python3 -I "$PARSER" grid); do
  code="$(curl -sS --retry 8 --retry-delay 5 --max-time 60 -o "$TMP/$ymd.idx" -w '%{http_code}' \
    "$BASE/gfs.$ymd/00/atmos/gfs.t00z.pgrb2.0p25.f024.idx")"
  if [[ "$code" == "404" ]]; then
    printf '%s\tmissing\tmissing\t-\n' "$ymd"
    echo "missing upstream: $ymd" >&2
    sleep 1
    continue
  fi
  [[ "$code" == "200" ]] || { echo "HTTP $code for $ymd" >&2; exit 1; }
  read -r off len < <(python3 -I "$PARSER" pick-idx "$TMP/$ymd.idx" "$ymd")
  printf '%s\t%s\t%s\t-\n' "$ymd" "$off" "$len"
  sleep 1
done
