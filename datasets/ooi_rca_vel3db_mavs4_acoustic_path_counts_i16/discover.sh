#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Metadata and small range probes only:
# month directory listings and one multipart range GET of 12 x 5,600 bytes per
# candidate day file; no full payloads.
#
# Usage: bash discover.sh OUTDIR   -> OUTDIR/sources.tsv, OUTDIR/prescreen.tsv
#
# Rule: every month directory of the three OOI Cabled Array VEL3D-B units
# (VEL3DB101 RS01SLBS-MJ01A Slope Base, VEL3DB301 RS03AXBS-MJ03A Axial Base,
# VEL3DB304 RS03INT2-MJ03D Axial International District vent field) is listed.
# Complete day files (<unit>_<ip>_2101_YYYYMMDDT0000_UTC.dat, last modified on
# their own date at >= 23:30, listed size >= 99 % of 82,080 x 112 bytes) from
# 2015-07-01 on are grouped per unit into 45-day slots counted from
# 2015-07-01. (Files before mid-2015, and VEL3DB304 until 2015-07, are
# unframed text carrying the path velocities as decimal cm/s instead of the
# raw hex words, and fail the pre-screen.) In each slot, days are tried in
# order of distance to the slot middle (day 22; ties: earlier day), at most 6
# per slot. One multipart range GET fetches 12 windows of 5,600 bytes
# (50 records) at 01:00, 03:00, ..., 23:00 UTC (offset = seconds x 112 bytes)
# and returns the file size, ETag and Last-Modified. A candidate passes when
# all 12 windows arrive, the file has >= 82,080 x 112 bytes, the windows hold
# >= 540 conforming MAVS-4 records and <= 2 non-conforming lines, and at least
# 3 of the 4 acoustic paths look healthy (<= 1 % corrupt words beyond
# |4096| counts, >= 20 distinct values). The first passing candidate fills
# the slot; slots with no passing candidate stay empty.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh OUTDIR}"
mkdir -p "$OUT"
BASE="https://rawdata.oceanobservatories.org/files"
UA="openzl-public-datasets-ooi-vel3db-discover/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
V3D=(python3 -I "$RECIPE_DIR/scripts/vel3d.py")

for u in RS01SLBS/MJ01A/VEL3DB101 RS03AXBS/MJ03A/VEL3DB301 RS03INT2/MJ03D/VEL3DB304; do
  unit="$(basename "$u")"
  for y in $(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$u/" \
             | grep -o 'href="20[0-9][0-9]/"' | tr -dc '0-9\n'); do
    for m in $(curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" "$BASE/$u/$y/" \
               | grep -o 'href="[01][0-9]/"' | tr -dc '0-9\n'); do
      curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" \
        --output "$TMP/list_${unit}_$y$m.html" "$BASE/$u/$y/$m/"
    done
  done
done
echo "listed $(ls "$TMP"/list_*.html | wc -l) unit-months" >&2
"${V3D[@]}" select --max-tries 6 "$TMP"/list_*.html > "$TMP/candidates.tsv"
RANGES="$("${V3D[@]}" offsets)"

printf 'slot\tunit\tday\tfilename\tsize_bytes\tetag\tlast_modified\turl\n' > "$OUT/sources.tsv"
printf 'slot\trank\tunit\tday\tsize_bytes\tverdict\trecords\tnonconforming\thealthy_paths\tA_min\tA_max\tB_min\tB_max\tC_min\tC_max\tD_min\tD_max\n' > "$OUT/prescreen.tsv"
done_slot=""
while IFS=$'\t' read -r slot rank unit day filename url; do
  [[ "$slot" != "$done_slot" ]] || continue
  rm -f "$TMP/h" "$TMP/b"
  if ! curl --silent --show-error --fail --max-time 120 --retry 3 --retry-all-errors --user-agent "$UA" \
       -D "$TMP/h" -o "$TMP/b" -r "$RANGES" "$url"; then
    printf '%s\t%s\t%s\t%s\t-\tfail_fetch\t-\t-\t-\t-\t-\t-\t-\t-\t-\t-\t-\n' "$slot" "$rank" "$unit" "$day" >> "$OUT/prescreen.tsv"
    continue
  fi
  etag="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' | tail -1)"
  lm="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="last-modified"{print $2}' | tail -1)"
  res="$("${V3D[@]}" prescreen --body "$TMP/b")"
  v="$(python3 -I -c '
import json, sys
r = json.loads(sys.argv[1])
g = lambda k: str(r.get(k, "-"))
print("\t".join([g("size"), r["verdict"], g("records"), g("nonconforming"), g("healthy_paths") or "-"]
                + [g(f"{p}_{e}") for p in "ABCD" for e in ("min", "max")]))
' "$res")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$slot" "$rank" "$unit" "$day" "$v" >> "$OUT/prescreen.tsv"
  if [[ "$(cut -f2 <<<"$v")" == pass ]]; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$slot" "$unit" "$day" "$filename" "$(cut -f1 <<<"$v")" "$etag" "$lm" "$url" >> "$OUT/sources.tsv"
    done_slot="$slot"
  fi
done < "$TMP/candidates.tsv"
echo "selected $(( $(wc -l < "$OUT/sources.tsv") - 1 )) unit-days" >&2
