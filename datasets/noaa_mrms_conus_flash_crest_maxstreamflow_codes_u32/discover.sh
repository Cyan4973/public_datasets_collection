#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
# For each selected day, list the S3 day prefix CONUS/FLASH_CREST_MAXSTREAMFLOW_00.00/<yyyymmdd>/
# (list-type=2, following continuation tokens) and pick the first object whose timestamp is
# >= 12:00:00 UTC. Prints plan rows (label, key, size, md5 = S3 ETag) in the format of
# scripts/plan.tsv. download.sh uses the pinned plan and never re-resolves keys; the SHA-256
# column of plan.tsv was added from the objects fetched at pin time (see README).
set -euo pipefail
BASE="https://noaa-mrms-pds.s3.amazonaws.com"
PREFIX="CONUS/FLASH_CREST_MAXSTREAMFLOW_00.00"
TARGET_HMS="${TARGET_HMS:-120000}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# day<TAB>label (regime note)
DAYS="$(cat <<'DAYS_EOF'
20210902	ida_remnants_northeast_flash_flood
20220728	eastern_kentucky_flash_flood
20221020	autumn_drought_low_flow
20230109	california_atmospheric_river
20240615	summer_routine
20240927	hurricane_helene_southern_appalachians
20250121	winter_arctic_outbreak_low_flow
20250406	ohio_mississippi_valley_april_flood
20250704	texas_hill_country_flash_flood
DAYS_EOF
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
for block in re.findall(r"<Contents>(.*?)</Contents>", d, re.S):
    k = re.search(r"<Key>([^<]+)</Key>", block).group(1)
    e = re.search(r"<ETag>([^<]+)</ETag>", block).group(1)
    s = re.search(r"<Size>(\d+)</Size>", block).group(1)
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
