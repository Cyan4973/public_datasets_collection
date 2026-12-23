#!/usr/bin/env bash
# Re-derive sources.tsv (author-time tool; download.sh does NOT run this).
# 1. ESO TAP sync query on dbo.raw: VIRCAM SCIENCE Ks frames with DIT 10 s, NDIT 6 of the
#    UltraVISTA programmes 179.A-2005 and 198.A-2003.
# 2. scripts/discover_select.py: 40 months evenly spread over the survey span, middle frame of
#    each month (header-metadata rule fixed before looking at pixels).
# 3. Per pick: a 64 KiB (128 KiB if needed) Range GET of the .fits.fz, header regime check
#    (scripts/vircam_fits.py check-prefix), the DET1.CHIP1 byte extent, the SHA-256 of the
#    primary+ext1 headers and the DATASUM / ZDATASUM cards to be verified at download time.
#    A pick that fails the header check is replaced by the next fallback of the same month.
# Output: sources.tsv next to this script (raw TAP CSV and probe logs stay under $WORK).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${WORK:-/tmp/autocollect/eso_vista_vircam_ultravista_ks_raw_ndit_sum_counts_i32/discover}"
UA="openzl-public-datasets-vircam-ultravista/1.0"
mkdir -p "$WORK"

QUERY="SELECT dp_id,instrument,dp_cat,filter_path,det_dit,det_ndit,prog_id,exposure,object,ob_name,tpl_expno,release_date FROM dbo.raw WHERE instrument='VIRCAM' AND dp_cat='SCIENCE' AND filter_path='Ks' AND det_dit=10.0 AND det_ndit=6 AND (prog_id LIKE '179.A-2005%' OR prog_id LIKE '198.A-2003%') ORDER BY dp_id"
curl -fsS --max-time 600 --retry 3 -G "https://archive.eso.org/tap_obs/sync" \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" --data-urlencode "FORMAT=csv" \
  --data-urlencode "MAXREC=200000" --data-urlencode "QUERY=$QUERY" -o "$WORK/tap.csv"
echo "tap_rows=$(($(wc -l < "$WORK/tap.csv") - 1)) tap_sha256=$(sha256sum "$WORK/tap.csv" | cut -d' ' -f1)"

python3 -I -B "$RECIPE_DIR/scripts/discover_select.py" "$WORK/tap.csv" > "$WORK/selection.tsv"

out="$WORK/sources.tsv"
printf 'month\trank\tmonth_frames\tdp_id\turl\tfile_size\textent_bytes\theader_bytes\theader_sha256\tdatasum\tzdatasum\tdate_obs\tprog_id\tobject\tob_name\tairmass_start\tchip_id\n' > "$out"
: > "$WORK/rejected.txt"
while IFS=$'\t' read -r month rank nframes cands <&3; do
  picked=""
  for dp in ${cands//,/ }; do
    url="https://dataportal.eso.org/dataportal_new/file/$dp"
    facts=""
    for nb in 65536 131072; do
      pre="$WORK/$dp.prefix"
      curl -fsS -L --max-time 120 --retry 3 --user-agent "$UA" -r "0-$((nb - 1))" -D "$WORK/$dp.hdr" -o "$pre" "$url"
      if facts="$(python3 -I -B "$RECIPE_DIR/scripts/vircam_fits.py" check-prefix "$pre" "$dp" 2>"$WORK/$dp.err")"; then
        break
      fi
      grep -q "truncated header" "$WORK/$dp.err" || break
      facts=""
    done
    if [ -z "$facts" ]; then
      echo "$month $dp $(cat "$WORK/$dp.err")" >> "$WORK/rejected.txt"
      echo "reject $month $dp: $(cat "$WORK/$dp.err")"
      continue
    fi
    size="$(tr -d '\r' < "$WORK/$dp.hdr" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); s=a[2]} END{print s}')"
    [ -n "$size" ] || { echo "FATAL: no Content-Range total for $dp"; exit 1; }
    get() { printf '%s\n' "$facts" | tr '\t' '\n' | sed -n "s/^$1=//p"; }
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
      "$month" "$rank" "$nframes" "$dp" "$url" "$size" "$(get extent)" "$(get header_end)" "$(get header_sha256)" \
      "$(get datasum)" "$(get zdatasum)" "$(get date_obs)" "$(get prog_id)" "$(get object)" "$(get ob_name)" \
      "$(get airmass_start)" "$(get chip_id)" >> "$out"
    echo "pinned $month $dp extent=$(get extent) file_size=$size"
    picked="$dp"
    break
  done
  [ -n "$picked" ] || { echo "FATAL: no candidate of $month passed the header check"; exit 1; }
done 3< "$WORK/selection.tsv"

# Append the TAP release_date (end of proprietary period) and fail on any frame not yet public.
python3 -I -B - "$WORK/tap.csv" "$out" <<'PY'
import csv, datetime, sys
rel = {r["dp_id"]: r["release_date"] for r in csv.DictReader(open(sys.argv[1], encoding="utf-8", newline=""))}
lines = open(sys.argv[2], encoding="utf-8").read().splitlines()
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
out = [lines[0] + "\trelease_date"]
for line in lines[1:]:
    dp = line.split("\t")[3]
    r = rel[dp]
    if not r or r[:19] > now:
        raise SystemExit(f"FATAL: {dp} not public yet (release_date {r!r})")
    out.append(line + "\t" + r)
open(sys.argv[2], "w", encoding="utf-8").write("\n".join(out) + "\n")
PY

cp "$out" "$RECIPE_DIR/sources.tsv"
echo "frames=$(($(wc -l < "$out") - 1)) extent_total=$(awk -F'\t' 'NR>1{s+=$7} END{print s}' "$out") rejected=$(wc -l < "$WORK/rejected.txt")"
