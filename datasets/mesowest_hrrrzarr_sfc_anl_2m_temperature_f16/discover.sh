#!/usr/bin/env bash
# Regenerate scripts/plan.tsv: for every candidate date (winter 12Z set: 1st and 15th
# of Dec/Jan/Feb, 2016-12-01 .. 2024-02-15) and both series (2m TMP, 2m SPFH),
# list the zarr array prefix of s3://hrrrzarr (anonymous ListObjectsV2), require
# the exact pinned .zarray ('<f2', [1059,1799], [150,150], blosc lz4 shuffle 1)
# and all 96 chunk objects '0.0' .. '7.11', and pin the sha256 of the sorted
# 'name<TAB>size<TAB>md5' listing (S3 ETags of these single-part objects are
# their MD5). A date is kept only when BOTH series are complete; skipped dates
# are written to scripts/discover_skipped.tsv. Metadata only (~2 small GETs per
# field); not part of the download path.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARSER="$RECIPE_DIR/scripts/hrrrzarr.py"
BASE="https://hrrrzarr.s3.amazonaws.com"
TMP="$(mktemp -d /tmp/hrrrzarr_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

python3 -I "$PARSER" selftest
plan_tmp="$TMP/plan.tsv"
skip_tmp="$TMP/skipped.tsv"
printf 'date\tseries\tchunk_count\tchunk_bytes\tlisting_sha256\n' > "$plan_tmp"
printf 'date\tseries\treason\n' > "$skip_tmp"

for d in $(python3 -I "$PARSER" dates); do
  rows=()
  ok=1
  for s in tmp_2m_anl_f16 spfh_2m_anl_f16; do
    case "$s" in
      tmp_2m_anl_f16) lv="2m_above_ground/TMP" ;;
      spfh_2m_anl_f16) lv="2m_above_ground/SPFH" ;;
    esac
    prefix="sfc/$d/${d}_12z_anl.zarr/$lv/$lv/"
    if ! curl -fsS --retry 5 --retry-delay 3 --max-time 60 -o "$TMP/list.xml" \
        "$BASE/?list-type=2&max-keys=1000&prefix=$prefix"; then
      printf '%s\t%s\tlisting failed\n' "$d" "$s" >> "$skip_tmp"; ok=0; continue
    fi
    if ! out="$(python3 -I "$PARSER" listing "$TMP/list.xml" "$TMP/listing.tsv" "$prefix" 2>&1)"; then
      printf '%s\t%s\tlisting unparsable: %s\n' "$d" "$s" "$out" >> "$skip_tmp"; ok=0; continue
    fi
    read -r digest nch nbytes <<< "$out"
    if [[ "$nch" != 96 ]] || ! grep -q $'^\\.zarray\t' "$TMP/listing.tsv"; then
      printf '%s\t%s\tincomplete: %s chunk objects\n' "$d" "$s" "$nch" >> "$skip_tmp"; ok=0; continue
    fi
    if ! curl -fsS --retry 5 --retry-delay 3 --max-time 60 -o "$TMP/zarray" "$BASE/${prefix}.zarray" \
        || ! python3 -I "$PARSER" check-zarray "$TMP/zarray" 2> "$TMP/err"; then
      printf '%s\t%s\tzarray mismatch: %s\n' "$d" "$s" "$(tr '\n' ' ' < "$TMP/err")" >> "$skip_tmp"; ok=0; continue
    fi
    rows+=("$(printf '%s\t%s\t%s\t%s\t%s' "$d" "$s" "$nch" "$nbytes" "$digest")")
  done
  if [[ $ok -eq 1 ]]; then
    printf '%s\n' "${rows[@]}" >> "$plan_tmp"
    echo "ok $d"
  else
    echo "skip $d"
  fi
done

mv "$plan_tmp" "$RECIPE_DIR/scripts/plan.tsv"
mv "$skip_tmp" "$RECIPE_DIR/scripts/discover_skipped.tsv"
echo "plan rows: $(($(wc -l < "$RECIPE_DIR/scripts/plan.tsv") - 1))"
awk -F'\t' 'NR>1{b+=$4} END{print "chunk bytes:", b}' "$RECIPE_DIR/scripts/plan.tsv"
