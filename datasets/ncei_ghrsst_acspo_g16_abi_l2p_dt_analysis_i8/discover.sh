#!/usr/bin/env bash
# Documents (and can regenerate) how sources.tsv was resolved.  Not run by
# download.sh.  It makes only metadata requests: the 2024 directory listing,
# one listing per selected day, one HEAD per granule, and (unless PROBE=0)
# about 3 MB of HTTP range reads per granule to decode dt_analysis remotely
# and record its fill fraction (scripts/probe_ranges.py).
#
# Rule:
#   1. Candidate dates: the 1st and the 15th of every month of 2024.
#   2. For each candidate date take the first day D in [date, date+6] whose
#      day-of-year directory exists under
#      https://www.ncei.noaa.gov/data/oceans/ghrsst/L2P/GOES16/STAR/2024/
#      and lists the 21:00 UTC hourly granule
#      <YYYYMMDD>210000-STAR-L2P_GHRSST-SSTsubskin-ABI_G16-ACSPO_V2.70-v02.0-fv01.0.nc
#      (upstream misses whole days and single hours; e.g. 2024-01-01 has no
#      21 UTC file).  A date with no such day in its window, or whose day was
#      already taken, is dropped (2024-12-01: DOY 329-349 are absent).
#   3. 21 UTC had the lowest whole-disk fill among the hours probed; one fixed
#      hour keeps the diurnal regime constant.  Hours are never mixed.
#   4. HEAD each file for Content-Length, ETag and Last-Modified.
# Output: sources.tsv next to this script.  The sha256 column is "-" until the
# first verified download; then it is filled from
# $DATA_DIR/downloads/<id>/sha256.observed.tsv (see README).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://www.ncei.noaa.gov/data/oceans/ghrsst/L2P/GOES16/STAR/2024"
SUFFIX="-STAR-L2P_GHRSST-SSTsubskin-ABI_G16-ACSPO_V2.70-v02.0-fv01.0.nc"
HOUR="21"
PROBE="${PROBE:-1}"
WORK="${TMPDIR:-/tmp}/acspo_g16_discover.$$"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT

curl -fsS --max-time 120 "$BASE/" > "$WORK/year.html"
printf 'doy\tdate\tfilename\tsize\tetag\tlast_modified\tprobe_fill_fraction\tsha256\n' > "$WORK/sources.tsv"
taken=" "
for month in $(seq 1 12); do
  for day in 1 15; do
    target="$(printf '2024-%02d-%02d' "$month" "$day")"
    found=""
    for shift in 0 1 2 3 4 5 6; do
      date="$(date -u -d "$target +$shift day" +%Y-%m-%d)"
      [ "${date:0:4}" = "2024" ] || break
      doy="$(date -u -d "$date" +%j)"
      grep -q "href=\"$doy/\"" "$WORK/year.html" || continue
      fn="$(date -u -d "$date" +%Y%m%d)${HOUR}0000${SUFFIX}"
      curl -fsS --max-time 120 "$BASE/$doy/" > "$WORK/day.html"
      if grep -q "href=\"$fn\"" "$WORK/day.html"; then
        found="$doy"
        break
      fi
    done
    if [ -z "$found" ] || [[ "$taken" == *" $found "* ]]; then
      echo "drop $target (no unused day with a ${HOUR} UTC granule within 6 days)" >&2
      continue
    fi
    taken="$taken$found "
    url="$BASE/$doy/$fn"
    curl -fsS --max-time 60 -I "$url" | tr -d '\r' > "$WORK/head.txt"
    size="$(awk 'tolower($1)=="content-length:"{v=$2} END{print v}' "$WORK/head.txt")"
    etag="$(awk 'tolower($1)=="etag:"{v=$2} END{print v}' "$WORK/head.txt" | tr -d '"')"
    lm="$(grep -i '^last-modified:' "$WORK/head.txt" | tail -1 | cut -d' ' -f2-)"
    fill="-"
    if [ "$PROBE" = "1" ]; then
      line="$(python3 -I "$RECIPE_DIR/scripts/probe_ranges.py" "$url" "$size" "$fn")"
      fill="$(echo "$line" | cut -f1)"
      echo "probe $fn $line" >&2
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t-\n' "$doy" "$date" "$fn" "$size" "$etag" "$lm" "$fill" >> "$WORK/sources.tsv"
    echo "resolved target=$target -> $date doy=$doy size=$size fill=$fill" >&2
  done
done
cp "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"
echo "wrote $RECIPE_DIR/sources.tsv ($(($(wc -l < "$RECIPE_DIR/sources.tsv") - 1)) granules)" >&2
