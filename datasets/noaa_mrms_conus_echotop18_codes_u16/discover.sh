#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For each selected 2024 day, list the S3 day prefix CONUS/EchoTop_18_00.50/<yyyymmdd>/
# (list-type=2, following continuation tokens) and pick the first object whose
# timestamp is >= 21:00:00 UTC. Prints plan rows (label, key, size, md5 = ETag)
# in the format of scripts/plan.tsv. The pinned plan was produced by this script on
# 2026-12-15; download.sh uses the pinned plan and never re-resolves keys.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://noaa-mrms-pds.s3.amazonaws.com"
PREFIX="CONUS/EchoTop_18_00.50"
TARGET_HMS="${TARGET_HMS:-210000}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# day<TAB>label (season / regime note)
DAYS="$(cat <<'EOF'
20240115	winter_arctic_outbreak_quiet
20240209	winter_gulf_coast_convection
20240314	spring_ohio_valley_severe
20240427	spring_plains_tornado_outbreak
20240506	spring_oklahoma_tornado_outbreak
20240521	spring_iowa_derecho_tornadoes
20240615	summer_routine_convection
20240708	summer_hurricane_beryl_inland
20240715	summer_midwest_derecho
20240808	summer_tropical_storm_debby
20240926	autumn_hurricane_helene
20241009	autumn_hurricane_milton
20241020	autumn_drought_quiet
20241115	autumn_routine
20241215	winter_routine
20241228	winter_southeast_tornado_outbreak
EOF
)"

printf 'label\tkey\tsize\tmd5\n'
while IFS=$'\t' read -r day label; do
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
  python3 -I - "$TMP/keys" "$day" "$TARGET_HMS" "$label" <<'PY'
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
