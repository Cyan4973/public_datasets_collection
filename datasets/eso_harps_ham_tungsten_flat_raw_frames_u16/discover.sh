#!/usr/bin/env bash
# Re-derive sources.tsv (author-time tool; download.sh does NOT run this).
# 1. ESO TAP query on dbo.raw for 25 s HAM tungsten flats (HARPS_ech_cal_tunAB, LAMP,LAMP,TUN), 2018-2022.
# 2. scripts/discover_select.py: one frame per even-month 15th (first exposure of the first sequence).
# 3. Per frame: a 128 KiB Range GET of the .fits.Z (size from Content-Range, SHA-256 of the prefix),
#    partial gzip -dc of that prefix, and the primary + first-extension header regime check.
# Output: sources.tsv next to this script (and the raw TAP CSV under $WORK).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/eso_harps_ham_tungsten_flat_raw_frames_u16/discover}"
UA="openzl-public-datasets-harps-flats/1.0"
PREFIX_BYTES=131072
mkdir -p "$WORK"

QUERY="select dp_id,exposure,date_obs,tpl_start,tpl_expno,tpl_nexp,ins_mode from dbo.raw where instrument='HARPS' and dp_type='LAMP,LAMP,TUN' and tpl_id='HARPS_ech_cal_tunAB' and exposure between 24.99 and 25.0 and date_obs between '2018-01-01' and '2022-12-31' order by dp_id"
curl -fsS --max-time 300 --retry 3 -G "https://archive.eso.org/tap_obs/sync" \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" --data-urlencode "FORMAT=csv" \
  --data-urlencode "MAXREC=50000" --data-urlencode "QUERY=$QUERY" -o "$WORK/tap.csv"
echo "tap_rows=$(($(wc -l < "$WORK/tap.csv") - 1))"

python3 -I -B "$RECIPE_DIR/scripts/discover_select.py" "$WORK/tap.csv" > "$WORK/selection.tsv"

out="$WORK/sources.tsv"
printf 'target_day\tdp_id\turl\tsize_bytes\tprefix_bytes\tprefix_sha256\tdate_obs\texptime\ttpl_start\ttpl_nexp\tprimary_header_bytes\tprimary_header_sha256\tprog_id\n' > "$out"
while IFS=$'\t' read -r target dp date_obs exposure tpl_start nexp <&3; do
  url="https://dataportal.eso.org/dataportal_new/file/$dp"
  pre="$WORK/$dp.prefix.Z"
  hdr="$WORK/$dp.headers"
  curl -fsS -L --max-time 120 --retry 3 --user-agent "$UA" -r "0-$((PREFIX_BYTES - 1))" -D "$hdr" -o "$pre" "$url"
  size="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); s=a[2]} END{print s}')"
  [ "$(stat -c %s "$pre")" = "$PREFIX_BYTES" ] || { echo "FATAL: short prefix for $dp"; exit 1; }
  [ -n "$size" ] || { echo "FATAL: no Content-Range total for $dp"; exit 1; }
  psha="$(sha256sum "$pre" | cut -d' ' -f1)"
  { gzip -dc < "$pre" 2>/dev/null || true; } > "$WORK/$dp.prefix.fits"
  facts="$(python3 -I -B "$RECIPE_DIR/scripts/harps_fits.py" check-prefix "$WORK/$dp.prefix.fits")"
  hb="$(printf '%s\n' "$facts" | tr '\t' '\n' | sed -n 's/^primary_header_bytes=//p')"
  hs="$(printf '%s\n' "$facts" | tr '\t' '\n' | sed -n 's/^primary_header_sha256=//p')"
  ex="$(printf '%s\n' "$facts" | tr '\t' '\n' | sed -n 's/^exptime=//p')"
  hd="$(printf '%s\n' "$facts" | tr '\t' '\n' | sed -n 's/^date_obs=//p')"
  pg="$(printf '%s\n' "$facts" | tr '\t' '\n' | sed -n 's/^prog_id=//p')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$target" "$dp" "$url" "$size" "$PREFIX_BYTES" "$psha" "$hd" "$ex" "$tpl_start" "$nexp" "$hb" "$hs" "$pg" >> "$out"
  echo "pinned $target $dp size=$size exptime=$ex"
done 3< "$WORK/selection.tsv"

cp "$out" "$RECIPE_DIR/sources.tsv"
echo "frames=$(($(wc -l < "$out") - 1)) total_bytes=$(awk -F'\t' 'NR>1{s+=$4} END{print s}' "$out")"
