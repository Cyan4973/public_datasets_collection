#!/usr/bin/env bash
# One-off resolver that produced sources.tsv (NOT part of download/build).
#
#  1. advancedsearch over collection:hamiltonbioacousticsfieldrecordings
#     (identifier, licenseurl, addeddate, date, title; 4,051 items on 2026-12-21).
#  2. Keep HNCSW1-5 items (case-insensitive identifier HNCSW<r><yyyymmdd>)
#     whose licenseurl is CC BY 4.0 (http or https form), uploaded before
#     2021-01-01 (Internet Archive FLAC derives of that era carry vendor
#     'reference libFLAC 1.3.1 20141125'; 2021 derives use 1.3.3), with a
#     named site in the title ('Unknown' dropped).
#  3. Group by (recorder, site, meteorological season); 36 groups. Within a
#     group try items by distance from the group's median recording date
#     (at most 6 per group).
#  4. Per item: /metadata/<item> (licenseurl re-checked); the slot file is
#     the first 40-minute (length 2399-2401 s) FLAC derive of a WAV original
#     whose start time is >= 06:00:00.
#  5. Range-GET the first 192 KiB of that FLAC: STREAMINFO must be 48 kHz /
#     1 ch / 16 bit / blocksize 4096, the vendor must be libFLAC 1.3.1, and
#     the prefix frames must walk with CRC-8/CRC-16 and QLP precision 12.
#  6. The first passing item per group goes into sources.tsv with the
#     metadata size/md5/sha1/mtime of the slot file.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${DISCOVER_WORK:-/tmp/autocollect/ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16/discover}"
UA="openzl-public-datasets-hamilton-flac-qlp/1.0"
SEL="$RECIPE_DIR/scripts/discover_select.py"
mkdir -p "$WORK/meta" "$WORK/prefix"

curl -fsS --max-time 180 --retry 5 --retry-all-errors -A "$UA" -o "$WORK/search.json" \
  'https://archive.org/advancedsearch.php?q=collection%3Ahamiltonbioacousticsfieldrecordings&fl%5B%5D=identifier&fl%5B%5D=licenseurl&fl%5B%5D=addeddate&fl%5B%5D=date&fl%5B%5D=title&rows=5000&output=json'
python3 -I "$SEL" groups "$WORK/search.json" > "$WORK/candidates.tsv"

out="$WORK/sources.tsv.new"
printf 'identifier\tfile\tsize_bytes\tmd5\tsha1\tmtime\trecorder\tsite\tseason\trecording_date\tlicenseurl\ttotal_samples\n' > "$out"
done_group=""
cur_group=""
tries=0
while IFS=$'\t' read -r gkey ident rec site seas ymd lic; do
  [ "$gkey" = "$done_group" ] && continue
  if [ "$gkey" != "$cur_group" ]; then cur_group="$gkey"; tries=0; fi
  tries=$((tries + 1))
  if [ "$tries" -gt 6 ]; then continue; fi  # at most 6 items tried per group
  mj="$WORK/meta/$ident.json"
  [ -s "$mj" ] || curl -fsS --max-time 120 --retry 5 --retry-all-errors -A "$UA" -o "$mj" "https://archive.org/metadata/$ident"
  pick="$(python3 -I "$SEL" pick "$mj")"
  if [ -z "$pick" ]; then echo "skip $ident: no slot file"; continue; fi
  IFS=$'\t' read -r fname fsize fmd5 fsha1 fmtime flen flic <<< "$pick"
  pf="$WORK/prefix/$ident.flac"
  [ -s "$pf" ] || curl -fsSL --max-time 120 --retry 5 --retry-all-errors -A "$UA" -r 0-196607 -o "$pf" \
    "https://archive.org/download/$ident/$fname"
  if res="$(python3 -I "$SEL" check "$pf")"; then
    tot="$(python3 -I -c 'import json,sys; print(json.loads(sys.argv[1])["total_samples"])' "$res")"
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$ident" "$fname" "$fsize" "$fmd5" "$fsha1" "$fmtime" \
      "$rec" "$site" "$seas" "$ymd" "$flic" "$tot" >> "$out"
    echo "ok $gkey $ident $fname"
    done_group="$gkey"
  else
    echo "skip $ident $fname: $res"
  fi
done < "$WORK/candidates.tsv"
mv "$out" "$RECIPE_DIR/sources.tsv"
python3 -I -c 'import sys
rows=open(sys.argv[1]).read().splitlines()[1:]
print(len(rows), "files", sum(int(r.split("\t")[2]) for r in rows), "bytes")' "$RECIPE_DIR/sources.tsv"
