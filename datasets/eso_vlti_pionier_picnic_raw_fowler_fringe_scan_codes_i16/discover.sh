#!/usr/bin/env bash
# Re-derive sources.tsv (author-time tool; download.sh does NOT run this).
# 1. ESO TAP query on dbo.raw: PIONIER SCIENCE FRINGE,OBJECT raw files before 2014-11-01
#    (PICNIC detector era; RAPID replaced it in late 2014).
# 2. scripts/discover_select.py candidates: (night, object) groups, ranks 0-1 per night.
# 3. Per group, up to MAX_TRY files in time order: 400,000-byte Range GET of the .fits.Z
#    (size from Content-Range), partial gzip -dc, scripts/pionier_fits.py check-prefix
#    (full primary/IMAGING_DATA regime + central-pixel stats of the ~600 decoded rows).
#    The first file passing regime and quality checks represents the group.
# 4. scripts/discover_select.py final: all rank-0 groups + evenly spaced rank-1 groups.
# Output: sources.tsv next to this script (probe log and TAP CSV under $WORK).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/eso_vlti_pionier_picnic_raw_fowler_fringe_scan_codes_i16/discover}"
UA="openzl-public-datasets-pionier/1.0"
PROBE_BYTES=400000
PREFIX_BYTES=131072
MAX_TRY=3
mkdir -p "$WORK/probe"

QUERY="select dp_id,exp_start,object,prog_id,det_ndit,det_dit,exposure,filter_path,ins_mode,access_estsize,tpl_id,tpl_expno,tpl_nexp,tpl_start,release_date from dbo.raw where instrument='PIONIER' and dp_cat='SCIENCE' and dp_type='FRINGE,OBJECT' and exp_start<'2014-11-01' order by dp_id"
curl -fsS --max-time 600 --retry 3 -G "https://archive.eso.org/tap_obs/sync" \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" --data-urlencode "FORMAT=csv" \
  --data-urlencode "MAXREC=100000" --data-urlencode "QUERY=$QUERY" -o "$WORK/tap.csv"
echo "tap_rows=$(($(wc -l < "$WORK/tap.csv") - 1))"

python3 -I -B "$RECIPE_DIR/scripts/discover_select.py" candidates "$WORK/tap.csv" > "$WORK/candidates.tsv"
echo "candidate_groups=$(wc -l < "$WORK/candidates.tsv")"

probe="$WORK/probe.tsv"
printf 'night\trank\tdp_id\tstatus\turl\tsize_bytes\tprefix_bytes\tprefix_sha256\tprimary_header_bytes\tprimary_header_sha256\tdate_obs\tobject\tprog_id\tdit\tprefix_rows\tprefix_min\tprefix_max\tprefix_floor_min\tprefix_floor_max\tprefix_ramp_min\tprefix_ramp_median\tnote\n' > "$probe"
field() { printf '%s\n' "$1" | tr '\t' '\n' | sed -n "s/^$2=//p"; }
while IFS=$'\t' read -r night rank obj nfiles dps <&3; do
  try=0
  for dp in ${dps//,/ }; do
    try=$((try + 1)); [ "$try" -le "$MAX_TRY" ] || break
    url="https://dataportal.eso.org/dataportal_new/file/$dp"
    pre="$WORK/probe/$dp.prefix.Z"
    hdr="$WORK/probe/$dp.headers"
    if [ ! -s "$pre" ] || [ "$(stat -c %s "$pre")" != "$PROBE_BYTES" ]; then
      if ! curl -fsS -L --max-time 180 --retry 5 --retry-delay 10 --retry-all-errors --user-agent "$UA" \
           -r "0-$((PROBE_BYTES - 1))" -D "$hdr" -o "$pre" "$url"; then
        rm -f "$pre" "$hdr"
        echo "probe $night r$rank $dp status=fetch_error (transient; re-run discover.sh)"
        continue
      fi
    fi
    size="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); s=a[2]} END{print s}')"
    [ "$(stat -c %s "$pre")" = "$PROBE_BYTES" ] || { echo "FATAL: short probe for $dp"; exit 1; }
    [ -n "$size" ] || { echo "FATAL: no Content-Range total for $dp"; exit 1; }
    [ "$(head -c 2 "$pre" | od -An -tx1 | tr -d ' ')" = "1f9d" ] || { echo "FATAL: $dp is not a compress(1) stream"; exit 1; }
    psha="$(head -c "$PREFIX_BYTES" "$pre" | sha256sum | cut -d' ' -f1)"
    { gzip -dc < "$pre" 2>/dev/null || true; } > "$WORK/probe/$dp.prefix.fits"
    facts="$(python3 -I -B "$RECIPE_DIR/scripts/pionier_fits.py" check-prefix "$WORK/probe/$dp.prefix.fits" || true)"
    status=ok; note=""
    case "$facts" in
      REGIME_FAIL*) status=regime; note="${facts#REGIME_FAIL }" ;;
      "") status=error; note="no output" ;;
      *)
        # same policy as build.py / verify.py, on the decoded prefix rows (>= 1 complete scan)
        if [ "$(field "$facts" prefix_rails)" != "0" ]; then status=quality; note="ADC rail codes in prefix"; fi
        if [ "$(field "$facts" prefix_ramp_min)" -lt 100 ]; then status=quality; note="an output with scan ramp < 100 codes (no flux)"; fi
        if [ "$(field "$facts" prefix_floor_min)" -lt -30000 ] || [ "$(field "$facts" prefix_floor_max)" -gt -22000 ]; then
          status=quality; note="reset pedestal outside -30000..-22000"
        fi
        ;;
    esac
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
      "$night" "$rank" "$dp" "$status" "$url" "$size" "$PREFIX_BYTES" "$psha" \
      "$(field "$facts" primary_header_bytes)" "$(field "$facts" primary_header_sha256)" \
      "$(field "$facts" date_obs)" "$(field "$facts" object)" "$(field "$facts" prog_id)" "$(field "$facts" dit)" \
      "$(field "$facts" prefix_rows)" "$(field "$facts" prefix_min)" "$(field "$facts" prefix_max)" \
      "$(field "$facts" prefix_floor_min)" "$(field "$facts" prefix_floor_max)" "$(field "$facts" prefix_ramp_min)" "$(field "$facts" prefix_ramp_median)" "$note" >> "$probe"
    echo "probe $night r$rank $dp size=$size status=$status $note"
    [ "$status" = "ok" ] && break
  done
done 3< "$WORK/candidates.tsv"

python3 -I -B "$RECIPE_DIR/scripts/discover_select.py" final "$probe" > "$WORK/sources.tsv"
cp "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
echo "exposures=$(($(wc -l < "$WORK/sources.tsv") - 1)) total_bytes=$(awk -F'\t' 'NR>1{s+=$6} END{print s}' "$WORK/sources.tsv")"
