#!/usr/bin/env bash
# Documentation of how sources.tsv was produced (not part of download/build).
#
# 1. Fetch the Apache listings of mosaic_lidar_archive/{Snow1,ROV,RS,met}/ and
#    of every <project>.RiSCAN/lasfiles/ directory (48 projects, 306
#    'ScanPosNNN - SINGLESCANS - YYMMDD_HHMMSS.las' files on 2026-12-23).
# 2. scripts/mosaic_tls_z.py plan: for every project with at least 2 scans,
#    the scans ranked by DESCENDING ScanPos, excluding the lowest ScanPos (the
#    accepted reflectance recipe's source file). The 4 single-scan projects
#    are skipped.
# 3. Per project, range-GET bytes 0-2047 (LAS 1.4 header + VLRs, points start
#    at byte 1060) of the rank-0 (highest ScanPos) scan and validate it
#    (mosaic_tls_z.py check-header: LAS 1.4, PDRF 1, 34-byte records, offset
#    1060, X/Y/Z scale 0.00025, >= 1,000,000 points, rdbconvert export, RIEGL
#    extra bytes). On failure fall back to the next rank and record the reason
#    in the 'selection' column.
# 4. scripts/mosaic_tls_z.py make-sources: drop byte-identical copies (same
#    filename timestamp, point count, size and header digest; site order Snow1,
#    ROV, RS, met), assert no URL is in the reflectance recipe's sources.tsv,
#    record size, ETag, Last-Modified, point count, creation date, Z scale,
#    Z offset, header Z bounds and header digest. prefix_sha256 is filled
#    from the first driver download.
# Usage: bash discover.sh [WORK_DIR]   (default /tmp/autocollect/<id>/discover)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="arcticdata_mosaic_riegl_vz1000_tls_z_i32"
WORK="${1:-/tmp/autocollect/$DATASET_ID/discover}"
BASE="https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive"
TOOL="$RECIPE_DIR/scripts/mosaic_tls_z.py"
REFL_SOURCES="$REPO_ROOT/datasets/arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16/sources.tsv"
CURL=(curl --fail --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors --max-time 120)

mkdir -p "$WORK/listing" "$WORK/probe"
for site in Snow1 ROV RS met; do
  "${CURL[@]}" -o "$WORK/listing/$site.html" "$BASE/$site/"
  grep -o 'href="[^"?/][^"]*/"' "$WORK/listing/$site.html" | sed 's/^href="//; s/\/"$//' | while read -r proj; do
    "${CURL[@]}" -o "$WORK/listing/${site}__${proj}.html" "$BASE/$site/$proj/lasfiles/" < /dev/null
  done
done

python3 -I "$TOOL" plan --listing-dir "$WORK/listing" > "$WORK/plan.tsv"
: > "$WORK/chosen.tsv"
declare -A done_proj reason_proj
while IFS=$'\t' read -r site proj rank pos ts name url; do
  pk="$site/$proj"
  [ -n "${done_proj[$pk]:-}" ] && continue
  key="${site}__${proj}__ScanPos${pos}"
  if ! { [ -s "$WORK/probe/$key.bin" ] && [ "$(stat -c %s "$WORK/probe/$key.bin")" = 2048 ]; }; then
    "${CURL[@]}" --range 0-2047 --dump-header "$WORK/probe/$key.headers" -o "$WORK/probe/$key.bin" "$url" < /dev/null
  fi
  if msg="$(python3 -I "$TOOL" check-header --file "$WORK/probe/$key.bin")"; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$site" "$proj" "$rank" "$pos" "$ts" "$name" "$url" \
      "${reason_proj[$pk]:-none}" >> "$WORK/chosen.tsv"
    done_proj[$pk]=1
  else
    echo "fallback: $pk ScanPos$pos rejected: $msg" >&2
    reason_proj[$pk]="${reason_proj[$pk]:+${reason_proj[$pk]};}ScanPos${pos}_$(echo "$msg" | sed 's/^INVALID [^:]*: //; s/[^A-Za-z0-9.=-]/_/g' | cut -c1-60)"
  fi
done < "$WORK/plan.tsv"

python3 -I "$TOOL" make-sources --chosen "$WORK/chosen.tsv" --probe-dir "$WORK/probe" \
  --exclude-sources "$REFL_SOURCES" --out "$WORK/sources.tsv"
echo "review $WORK/sources.tsv and copy it to $RECIPE_DIR/sources.tsv"
