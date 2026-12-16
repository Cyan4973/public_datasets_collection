#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For each selected 2024 day and its assigned target time, list the S3 day prefix
# CONUS/PrecipFlag_00.00/<yyyymmdd>/ (list-type=2, following continuation tokens) and pick
# the first object whose timestamp is >= the target hhmmss. Prints plan rows
# (label, key, size, md5 = ETag) in the format of scripts/plan.tsv. The pinned plan was
# produced by this script on 2026-12-16; download.sh uses the pinned plan and never
# re-resolves keys.
#
# Target hours rotate through 21,00,03,06,09,12,15,18 UTC in day order, so each of the
# eight synoptic hours is used five times and each spans the whole year (the diurnal
# convective cycle and night-time stratiform/snow regimes are both represented).
set -euo pipefail
BASE="https://noaa-mrms-pds.s3.amazonaws.com"
PREFIX="CONUS/PrecipFlag_00.00"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# day<TAB>target hhmmss<TAB>label (season / weather note for the day; at the chosen hour a
# given system may not be at its peak)
DAYS="$(cat <<'EOF'
20240109	210000	winter_southeast_storm_tornadoes
20240113	000000	winter_midwest_blizzard
20240116	030000	winter_southern_snow
20240122	060000	winter_freezing_rain_south
20240204	090000	winter_california_atmospheric_river
20240213	120000	winter_northeast_snowstorm
20240228	150000	winter_great_lakes_snow_squalls
20240302	180000	winter_sierra_blizzard
20240314	210000	spring_ohio_valley_severe
20240323	000000	spring_northeast_rain_snow
20240402	030000	spring_ohio_valley_severe_wrap_snow
20240416	060000	spring_plains_storms
20240427	090000	spring_plains_tornado_outbreak
20240506	120000	spring_oklahoma_tornado_outbreak
20240516	150000	spring_houston_derecho
20240521	180000	spring_iowa_derecho_tornadoes
20240526	210000	spring_memorial_day_outbreak
20240606	000000	summer_routine_convection
20240619	030000	summer_tropical_storm_alberto
20240626	060000	summer_midwest_flooding
20240708	090000	summer_hurricane_beryl_inland
20240715	120000	summer_midwest_derecho
20240727	150000	summer_routine_convection
20240806	180000	summer_tropical_storm_debby
20240815	210000	summer_monsoon_convection
20240825	000000	summer_routine_convection
20240905	030000	late_summer_routine
20240911	060000	autumn_hurricane_francine
20240926	090000	autumn_hurricane_helene
20241004	120000	autumn_quiet
20241009	150000	autumn_hurricane_milton
20241020	180000	autumn_drought_quiet
20241030	210000	autumn_plains_storms
20241105	000000	autumn_southern_plains_heavy_rain
20241115	030000	autumn_routine
20241121	060000	autumn_west_coast_atmospheric_river
20241130	090000	winter_great_lakes_lake_effect_snow
20241205	120000	winter_lake_effect_snow
20241215	150000	winter_routine
20241228	180000	winter_southeast_tornado_outbreak
EOF
)"

printf 'label\tkey\tsize\tmd5\n'
while IFS=$'\t' read -r day target label; do
  [[ -n "$day" ]] || continue
  : > "$TMP/keys"
  next_cursor=""
  while :; do
    url="$BASE/?list-type=2&prefix=$PREFIX/$day/"
    [[ -n "$next_cursor" ]] && url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$next_cursor")"
    curl -fsS --retry 5 --max-time 120 "$url" -o "$TMP/page.xml"
    python3 -I - "$TMP/page.xml" >> "$TMP/keys" <<'PY'
import re, sys
d = open(sys.argv[1]).read()
for k, e, s in re.findall(r"<Key>([^<]+)</Key><LastModified>[^<]*</LastModified><ETag>([^<]+)</ETag><Size>(\d+)</Size>", d):
    print(k, e.replace("&quot;", "").strip('"'), s, sep="\t")
PY
    next_cursor="$(python3 -I -c 'import re,sys;d=open(sys.argv[1]).read();m=re.search(r"<IsTruncated>true</IsTruncated>",d);t=re.search(r"<NextContinuationToken>([^<]+)</NextContinuationToken>",d);print(t.group(1) if (m and t) else "")' "$TMP/page.xml")"
    [[ -n "$next_cursor" ]] || break
  done
  python3 -I - "$TMP/keys" "$day" "$target" "$label" <<'PY'
import sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1]) if l.strip()]
day, target, label = sys.argv[2], sys.argv[3], sys.argv[4]
best = None
for k, e, s in sorted(rows):
    ts = k.rsplit("_", 1)[-1].split(".")[0]          # yyyymmdd-hhmmss
    if ts[:8] == day and ts[9:] >= target and k.endswith(".grib2.gz"):
        best = (k, e, s)
        break
if best is None:
    sys.exit(f"no object at/after {target} on {day}")
k, e, s = best
if len(e) != 32 or "-" in e:
    sys.exit(f"ETag {e} is not a plain MD5 (multipart upload?)")
print(label, k, s, e, sep="\t")
PY
done <<< "$DAYS"
