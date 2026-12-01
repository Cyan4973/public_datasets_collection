#!/usr/bin/env bash
# Resolve and pin the AU930 2023 .16C soundings listed in sources.tsv.
# Metadata only: the 2023 year listing, one raw/ listing per selected day,
# and per selected file two 4096-byte range GETs (frequency blocks 0 and 120)
# whose Content-Range gives the exact file size. No full files are fetched.
#
# Selection rule:
#   days  - target dates 2023-MM-05 and 2023-MM-20 for every month; each is
#           replaced by the first listed day-of-year directory on or after
#           the target within the same month; duplicates are dropped (the
#           archive lacks DOY 052-089, so March has only DOY 090).
#   hours - every even UT hour 00, 02, ..., 22; the first listed .16C file
#           of that hour (normally HH:00:05) whose listing size is 760K and
#           whose probe passes; otherwise the next file in the same hour.
#   probe - Content-Range total exactly 778240 bytes; in both probed blocks
#           record type 12, preface date/time equal to the file name's day
#           and within 15 min of its start, preface frequency field equal to
#           (10 + block) x 100 kHz; amplitude bytes of the probed block not
#           flat (>= 16 distinct codes, mode share <= 0.6).
# The sha256 column is written as '-'; it is pinned from the first full
# download (download.sh records sha256.tsv; build/verify enforce it).
#
# Usage: bash discover.sh [OUT_TSV]   (default: sources.tsv next to this file)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
HELPER="$RECIPE_DIR/scripts/dgs16c.py"
BASE="https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/AU930/2023/individual"
UA="openzl-public-datasets-digisonde-16c/1.0"
TMP="$(mktemp -d /tmp/au930_16c_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

curl_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --connect-timeout 30 --max-time 120 --user-agent "$UA" "$@"
}

curl_small --output "$TMP/year.html" "$BASE/"
python3 "$HELPER" select-days --html "$TMP/year.html" > "$TMP/days.tsv"

printf 'target_date\tdoy\thour\tfilename\turl\tsize_bytes\tlast_modified\tblock0_time\tblock120_time\tsha256\n' > "$OUT.tmp"
while IFS=$'\t' read -r target doy; do
  curl_small --output "$TMP/raw_$doy.html" "$BASE/$doy/raw/"
  python3 "$HELPER" parse-listing --html "$TMP/raw_$doy.html" > "$TMP/files_$doy.tsv"
  for h in $(seq 0 2 22); do
    hh="$(printf '%02d' "$h")"
    chosen=""
    while IFS=$'\t' read -r name lm sizelabel; do
      [ "$sizelabel" = "760K" ] || { echo "skip $name: listed size $sizelabel" >&2; continue; }
      url="$BASE/$doy/raw/$name"
      res0=""; res120=""
      curl_small --range 0-4095 --dump-header "$TMP/b0.hdr" --output "$TMP/b0.bin" "$url"
      res0="$(python3 "$HELPER" probe --name "$name" --block 0 --block-bin "$TMP/b0.bin" --headers "$TMP/b0.hdr")"
      if [ "${res0%%$'\t'*}" = "OK" ]; then
        curl_small --range 491520-495615 --dump-header "$TMP/b1.hdr" --output "$TMP/b1.bin" "$url"
        res120="$(python3 "$HELPER" probe --name "$name" --block 120 --block-bin "$TMP/b1.bin" --headers "$TMP/b1.hdr")"
      fi
      if [ "${res0%%$'\t'*}" = "OK" ] && [ "${res120%%$'\t'*}" = "OK" ]; then
        IFS=$'\t' read -r _ size t0 <<< "$res0"
        IFS=$'\t' read -r _ _ t120 <<< "$res120"
        printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t-\n' "$target" "$doy" "$hh" "$name" "$url" \
          "$size" "$lm" "$t0" "$t120" >> "$OUT.tmp"
        echo "selected $target doy=$doy hour=$hh -> $name ($t0 .. $t120)" >&2
        chosen=1
        break
      fi
      echo "skip $name: block0=[$res0] block120=[$res120]" >&2
    done < <(grep -E "^AU930_2023${doy}${hh}[0-9]{4}\.16C"$'\t' "$TMP/files_$doy.tsv" || true)
    [ -n "$chosen" ] || echo "WARNING: no acceptable file for doy=$doy hour=$hh" >&2
  done
done < "$TMP/days.tsv"
mv "$OUT.tmp" "$OUT"
echo "wrote $OUT ($(($(wc -l < "$OUT") - 1)) files)" >&2
