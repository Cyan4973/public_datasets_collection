#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-15). Metadata and small
# range probes only: month directory listings and one multipart range GET of
# 12 x 4,400 bytes per candidate day file; no full payloads.
#
# Usage: bash discover.sh OUTDIR   -> OUTDIR/sources.tsv, OUTDIR/prescreen.tsv
#
# Rule: every month directory of CTDPFA102 (2014-10 .. 2026-08) is listed.
# Complete day files (CTDPFA102_10.33.3.195_2101_YYYYMMDDT0000_UTC.dat, last
# modified on their own date at >= 23:30) from 2015-07-01 on (the files before
# mid-2015-07 wrap the same records in ASCII <OOI-TS> text framing instead of
# binary port-agent frames, and fail the pre-screen) are grouped into 24-day
# slots counted from 2015-07-01. In each slot, days are tried in order of
# distance to the slot middle (day 12; ties: earlier day), at most 6 per slot.
# One multipart range GET fetches 12 windows of 4,400 bytes (100 records) at
# 01:00, 03:00, ..., 23:00 UTC (offset = seconds x 44 bytes) and returns the
# file size, ETag and Last-Modified. A candidate passes when all 12 windows
# arrive, they hold >= 900 conforming 26-hex records, no type-1 frame carries
# another hex layout, at most 2 frames are non-conforming, every T/C/P value
# is inside the plausible ranges of scripts/ctd.py, the pressure counts span
# >= 60,000 (the profiler was profiling, not parked all day) and the file has
# >= 3,608,000 bytes (82,000 records). The first passing candidate fills the
# slot; slots with no passing candidate stay empty.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh OUTDIR}"
mkdir -p "$OUT"
BASE="https://rawdata.oceanobservatories.org/files/RS01SBPS/SF01A/CTDPFA102"
UA="openzl-public-datasets-ooi-ctdpf-discover/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
CTD=(python3 -I "$RECIPE_DIR/scripts/ctd.py")

for y in $(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/" \
           | grep -o 'href="20[0-9][0-9]/"' | tr -dc '0-9\n'); do
  for m in $(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$y/" \
             | grep -o 'href="[01][0-9]/"' | tr -dc '0-9\n'); do
    curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" \
      --output "$TMP/list_$y$m.html" "$BASE/$y/$m/"
  done
done
echo "listed $(ls "$TMP"/list_*.html | wc -l) months" >&2
"${CTD[@]}" select --max-tries 6 "$TMP"/list_*.html > "$TMP/candidates.tsv"
RANGES="$("${CTD[@]}" offsets)"

printf 'slot\tday\tfilename\tsize_bytes\tetag\tlast_modified\turl\n' > "$OUT/sources.tsv"
printf 'slot\trank\tday\tsize_bytes\tverdict\trecords\tT_min\tT_max\tC_min\tC_max\tP_min\tP_max\n' > "$OUT/prescreen.tsv"
done_slot=""
while IFS=$'\t' read -r slot rank day filename; do
  [[ "$slot" != "$done_slot" ]] || continue
  url="$BASE/${day:0:4}/${day:4:2}/$filename"
  rm -f "$TMP/h" "$TMP/b"
  if ! curl --silent --show-error --fail --max-time 120 --retry 3 --retry-all-errors --user-agent "$UA" \
       -D "$TMP/h" -o "$TMP/b" -r "$RANGES" "$url"; then
    printf '%s\t%s\t%s\t-\tfail_fetch\t-\t-\t-\t-\t-\t-\t-\n' "$slot" "$rank" "$day" >> "$OUT/prescreen.tsv"
    continue
  fi
  etag="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' | tail -1)"
  lm="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  res="$("${CTD[@]}" prescreen --body "$TMP/b")"
  v="$(python3 -I -c '
import json, sys
r = json.loads(sys.argv[1])
g = lambda k: str(r.get(k, "-"))
print("\t".join([g("size"), r["verdict"], g("records")] + [g(f"{s}_{e}") for s in "TCP" for e in ("min", "max")]))
' "$res")"
  printf '%s\t%s\t%s\t%s\n' "$slot" "$rank" "$day" "$v" >> "$OUT/prescreen.tsv"
  if [[ "$(cut -f2 <<<"$v")" == pass ]]; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$slot" "$day" "$filename" "$(cut -f1 <<<"$v")" "$etag" "$lm" "$url" >> "$OUT/sources.tsv"
    done_slot="$slot"
  fi
done < "$TMP/candidates.tsv"
echo "selected $(( $(wc -l < "$OUT/sources.tsv") - 1 )) days" >&2
