#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-23). Metadata and small
# range probes only: month directory listings, one HEAD and one multipart
# range GET of 6 x 12,288 bytes per candidate day file; no full payloads.
#
# Usage: bash discover.sh OUTDIR   -> OUTDIR/sources.tsv, OUTDIR/prescreen.tsv
#
# Rule: every month directory of HPIESA101 (2014-10 .. 2026-12) is listed.
# A day qualifies when it has exactly one port-agent file
# (HPIESA101_10.33.5.5_2101_YYYYMMDDT00MM_UTC.dat, started 00:00 .. 00:09 --
# the port-agent day roll drifts to T0001 .. T0003 on some deployments; days
# with a restart file such as ..._20200601T1912_UTC.dat are excluded) and that
# file was last modified on its own date at >= 23:30 (complete day). Days from
# 2015-07-01 on are grouped into 15-day slots counted from 2015-07-01 (files
# before 2015-07-25 wrap the records in ASCII <OOI-TS> text framing instead of
# binary port-agent frames; they fail the pre-screen). In each slot, days are
# tried in order of distance to the slot middle (day 7; ties: earlier day), at
# most 4 per slot. HEAD gives size, ETag and Last-Modified; one multipart
# range GET fetches 6 windows of 12,288 bytes centred on the 6 sixths of the
# file. A candidate passes when all windows arrive, the file has >= 3,000,000
# bytes, the windows hold >= 400 CRC-valid '#3__DE' records with <= 3 CRC
# failures, every e1a value is inside the live range 1 .. 2^23-2 and e1a has
# >= 100 distinct values. The first passing candidate fills the slot; slots
# with no passing candidate stay empty.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh OUTDIR}"
mkdir -p "$OUT"
BASE="https://rawdata.oceanobservatories.org/files/RS01SLBS/LJ01A/HPIESA101"
UA="openzl-public-datasets-ooi-hpies-discover/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
HEF=(python3 -I "$RECIPE_DIR/scripts/hef.py")

for y in $(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/" \
           | grep -o 'href="20[0-9][0-9]/"' | tr -dc '0-9\n'); do
  for m in $(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$y/" \
             | grep -o 'href="[01][0-9]/"' | tr -dc '0-9\n'); do
    curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" \
      --output "$TMP/list_$y$m.html" "$BASE/$y/$m/"
  done
done
echo "listed $(ls "$TMP"/list_*.html | wc -l) months" >&2
"${HEF[@]}" select --max-tries 4 "$TMP"/list_*.html > "$TMP/candidates.tsv"
echo "$(cut -f1 "$TMP/candidates.tsv" | sort -u | wc -l) slots with candidates" >&2

printf 'slot\tday\tfilename\tsize_bytes\tetag\tlast_modified\turl\n' > "$OUT/sources.tsv"
printf 'slot\trank\tday\tsize_bytes\tverdict\trecords\tcrc_fail\te1a_min\te1a_max\te1a_distinct\n' > "$OUT/prescreen.tsv"
done_slot=""
while IFS=$'\t' read -r slot rank day filename; do
  [[ "$slot" != "$done_slot" ]] || continue
  url="$BASE/${day:0:4}/${day:4:2}/$filename"
  rm -f "$TMP/h" "$TMP/b"
  if ! curl --silent --show-error --fail --head --max-time 60 --retry 3 --retry-all-errors \
       --user-agent "$UA" -o "$TMP/h" "$url"; then
    printf '%s\t%s\t%s\t-\tfail_head\t-\t-\t-\t-\t-\n' "$slot" "$rank" "$day" >> "$OUT/prescreen.tsv"
    continue
  fi
  size="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="content-length"{print $2}' | tail -1)"
  etag="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' | tail -1)"
  lm="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  if (( size < 3000000 )); then
    printf '%s\t%s\t%s\t%s\tfail_size\t-\t-\t-\t-\t-\n' "$slot" "$rank" "$day" "$size" >> "$OUT/prescreen.tsv"
    continue
  fi
  if ! curl --silent --show-error --fail --max-time 120 --retry 3 --retry-all-errors --user-agent "$UA" \
       -o "$TMP/b" -r "$("${HEF[@]}" offsets --size "$size")" "$url"; then
    printf '%s\t%s\t%s\t%s\tfail_fetch\t-\t-\t-\t-\t-\n' "$slot" "$rank" "$day" "$size" >> "$OUT/prescreen.tsv"
    continue
  fi
  res="$("${HEF[@]}" prescreen --body "$TMP/b" --size "$size")"
  v="$(python3 -I -c '
import json, sys
r = json.loads(sys.argv[1])
g = lambda k: str(r.get(k, "-"))
print("\t".join([r["verdict"], g("records"), g("crc_fail"), g("e1a_min"), g("e1a_max"), g("e1a_distinct")]))
' "$res")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$slot" "$rank" "$day" "$size" "$v" >> "$OUT/prescreen.tsv"
  if [[ "$(cut -f1 <<<"$v")" == pass ]]; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$slot" "$day" "$filename" "$size" "$etag" "$lm" "$url" >> "$OUT/sources.tsv"
    done_slot="$slot"
  fi
done < "$TMP/candidates.tsv"
echo "selected $(( $(wc -l < "$OUT/sources.tsv") - 1 )) days" >&2
