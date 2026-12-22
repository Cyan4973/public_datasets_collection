#!/usr/bin/env bash
# Documentation / re-pinning helper (not part of the download path).
#
# Selection rule (deterministic):
#   1. Candidate dates: every 15th day from 2021-09-16 (the first daily prefix in
#      s3://noaa-nam-pds, found with the S3 list-type=2 listing) through 2026-11-03
#      (the last prefix on 2026-12-22): 2021-09-16, 2021-10-01, ..., 2026-10-26;
#      125 dates. Cycle 00 UTC, forecast hour 1, file
#      nam.<yyyymmdd>/nam.t00z.conusnest.hiresf01.tm00.grib2.
#   2. In the .idx sidecar, the unique non-sub-message line
#      'REFC:entire atmosphere (considered as a single layer):1 hour fcst' gives the
#      start offset; the end is the next larger offset (sub-messages such as
#      '15.1'/'15.2' share an offset).
#   3. The first 400 bytes of that range are parsed (sections 0-5 and the section-6
#      indicator) and must match the pinned layout exactly: grid 3.30 1799x1059
#      Lambert, product 4.0 category 16 / parameter 196, process 84, f01, surface
#      200; DRS 5.3 with R=-2000, E=0, D=2, nbits=15, order-2 differencing,
#      2 extra octets, ndata 1,905,065; bitmap indicator 0; section-0 length equal
#      to the idx-derived length.
#   A date whose listing prefix, file or idx is missing, or whose message deviates,
#   is skipped (recorded in candidates_all.tsv with the reason), never substituted.
#
# Output: scripts/plan.tsv (date, offset, length, sha256 '-') and
# scripts/candidates_all.tsv. The sha256 column is pinned afterwards from the first
# realized download (downloads/<id>/messages.tsv).
#
# usage: bash discover.sh [jobs]
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
JOBS="${1:-8}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export RECIPE_DIR TMP
export BASE="https://noaa-nam-pds.s3.amazonaws.com"

# 0) Daily prefixes from the anonymous S3 listing (paged with continuation tokens).
tok=""
: > "$TMP/prefixes.txt"
while :; do
  url="$BASE/?list-type=2&delimiter=/&prefix=nam.&max-keys=1000"
  if [[ -n "$tok" ]]; then
    url="$url&continuation-token=$(python3 -I -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$tok")"
  fi
  curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/page.xml" "$url"
  grep -o '<Prefix>nam\.[0-9]\{8\}/</Prefix>' "$TMP/page.xml" | sed 's/<[^>]*>//g; s/^nam\.//; s/\/$//' >> "$TMP/prefixes.txt" || true
  tok="$(grep -o '<NextContinuationToken>[^<]*' "$TMP/page.xml" | sed 's/<NextContinuationToken>//' || true)"
  [[ -z "$tok" ]] && break
done
echo "listing: $(wc -l < "$TMP/prefixes.txt") daily prefixes $(head -1 "$TMP/prefixes.txt")..$(tail -1 "$TMP/prefixes.txt")" >&2

one_date() {
  local d="$1" parser="$RECIPE_DIR/scripts/nam_refc_grib2.py"
  local url="$BASE/nam.$d/nam.t00z.conusnest.hiresf01.tm00.grib2"
  if ! grep -qx "$d" "$TMP/prefixes.txt"; then
    printf '%s\tskip\t-\t-\tno nam.%s/ prefix in listing\n' "$d" "$d" > "$TMP/$d.out"; return 0
  fi
  if ! curl -fsS --retry 5 --retry-delay 5 --max-time 60 -o "$TMP/$d.idx" "$url.idx"; then
    printf '%s\tskip\t-\t-\tt00z conusnest hiresf01 idx missing\n' "$d" > "$TMP/$d.out"; return 0
  fi
  local r off len
  if ! r="$(python3 -I "$parser" pick-idx "$TMP/$d.idx" "$d" 2> "$TMP/$d.err")"; then
    printf '%s\tskip\t-\t-\tidx: %s\n' "$d" "$(tr '\t\n' '  ' < "$TMP/$d.err")" > "$TMP/$d.out"; return 0
  fi
  read -r off len <<< "$r"
  [[ "$off" =~ ^[0-9]+$ && "$len" =~ ^[0-9]+$ ]] || { printf '%s\tskip\t-\t-\tbad idx range\n' "$d" > "$TMP/$d.out"; return 0; }
  curl -fsS --retry 5 --retry-delay 5 --max-time 60 -r "$off-$((off + 399))" -o "$TMP/$d.hdr" "$url"
  [[ "$(stat -c %s "$TMP/$d.hdr")" == 400 ]] || { printf '%s\tskip\t%s\t%s\tshort header read\n' "$d" "$off" "$len" > "$TMP/$d.out"; return 0; }
  local js
  if ! js="$(python3 -I "$parser" hdr "$TMP/$d.hdr" "$d" 2> "$TMP/$d.err")"; then
    printf '%s\tskip\t%s\t%s\theader: %s\n' "$d" "$off" "$len" "$(tr '\t\n' '  ' < "$TMP/$d.err")" > "$TMP/$d.out"; return 0
  fi
  python3 -I -c '
import json, sys
j = json.loads(sys.argv[1]); d, off, ln = sys.argv[2], sys.argv[3], int(sys.argv[4])
dev = list(j["deviations"])
if j["message_length"] != ln:
    dev.append("section-0 length %d != idx length %d" % (j["message_length"], ln))
print("%s\t%s\t%s\t%s\t%s" % (d, "keep" if not dev else "skip", off, ln, "; ".join(dev) or "ok"))
' "$js" "$d" "$off" "$len" > "$TMP/$d.out"
}
export -f one_date

python3 -I -c '
import datetime as dt
d = dt.date(2021, 9, 16)
while d <= dt.date(2026, 11, 3):
    print(d.strftime("%Y%m%d")); d += dt.timedelta(days=15)
' > "$TMP/dates.txt"
xargs -P "$JOBS" -I{} bash -c 'one_date "$@"' _ {} < "$TMP/dates.txt"

{
  printf 'date\tstatus\toffset\tlength\tnote\n'
  while read -r d; do cat "$TMP/$d.out"; done < "$TMP/dates.txt"
} > "$RECIPE_DIR/scripts/candidates_all.tsv"
{
  printf 'date\toffset\tlength\tsha256\n'
  awk -F'\t' '$2 == "keep" {printf "%s\t%s\t%s\t-\n", $1, $3, $4}' "$RECIPE_DIR/scripts/candidates_all.tsv"
} > "$RECIPE_DIR/scripts/plan.tsv"
echo "candidates=$(($(wc -l < "$RECIPE_DIR/scripts/candidates_all.tsv") - 1)) kept=$(($(wc -l < "$RECIPE_DIR/scripts/plan.tsv") - 1))" >&2
awk -F'\t' 'NR > 1 && $2 != "keep"' "$RECIPE_DIR/scripts/candidates_all.tsv" >&2
