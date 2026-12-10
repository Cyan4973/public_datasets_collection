#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-12-10). Metadata and small
# range probes only: month directory listings, HEAD requests and 4 KB range
# windows of candidate day files; no full payloads.
#
# Usage: bash discover.sh OUTDIR   -> OUTDIR/sources.tsv, OUTDIR/prescreen.tsv
#
# Rule: candidate months are the months in which SPKIRA102 carried OCR-507
# serial 0251 during a deployment that saw daylight (per 1 KB serial probes of
# the first file of every month, 2015-08 .. 2025-12), plus the adjacent
# transition months: 2015-08..11, 2017-07..09, 2019-06..11, 2025-08..12. The
# 2023-10..2024-08 deployment of the same serial is excluded: 80 pre-screened
# days 2023-10..2024-05 (prescreen_excluded_2023_2024.tsv, an earlier run of
# this script over those months) and spot probes on 2024-06-15, 07-10 and 08-05 never rose
# more than 0.13M counts above dark at any wavelength (the unit or profiler
# was dark all deployment). Every month is split into three slots (days 1-10
# target day 5, 11-20 target 15, 21-end target 25). Complete day files
# (..._YYYYMMDDT0000_UTC.dat last modified on their own date at >= 23:30) of a
# slot are tried in order of distance to the target day (ties: earlier day),
# at most 6 per slot. A candidate is selected when HEAD size >= 26,000,000
# bytes and the remote pre-screen passes: 25 4-KB windows at fractions k/48 of
# the file (k = 28..47 and 0..4, i.e. every 30 min from 14:00 to 02:00 UTC)
# hold >= 500 valid SATDI7 frames, all of serial 0251; channel 3 (490 nm)
# rises >= 1,200,000 counts above its 10th percentile (a daylight profile
# reached the near-surface layer); channels 1-5 (412-555 nm) each rise
# >= 120,000; every channel has >= 16 distinct values. The first passing
# candidate fills the slot; slots with no passing candidate stay empty.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:?usage: discover.sh OUTDIR}"
mkdir -p "$OUT"
BASE="https://rawdata.oceanobservatories.org/files/CE04OSPS/SF01B/SPKIRA102"
UA="openzl-public-datasets-ooi-spkir-discover/1.0"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
MONTHS="201508 201509 201510 201511 201707 201708 201709 201906 201907 201908 201909 201910 201911
202508 202509 202510 202511 202512"
for ym in $MONTHS; do
  curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" \
    --output "$TMP/list_$ym.html" "$BASE/${ym:0:4}/${ym:4:2}/" || echo "listing missing $ym" >&2
done
python3 -I "$RECIPE_DIR/scripts/spkir.py" select --max-tries 6 "$TMP"/list_*.html > "$TMP/candidates.tsv"

printf 'slot\tday\tfilename\tsize_bytes\tetag\tlast_modified\turl\n' > "$OUT/sources.tsv"
printf 'slot\trank\tday\tsize_bytes\tverdict\tframes\tserials\texcursions_ch1_ch7\n' > "$OUT/prescreen.tsv"
done_slot=""
while IFS=$'\t' read -r slot rank day filename; do
  [[ "$slot" != "$done_slot" ]] || continue
  url="$BASE/${day:0:4}/${day:4:2}/$filename"
  headers="$(curl --silent --show-error --fail --head --max-time 60 --retry 3 --user-agent "$UA" "$url" | tr -d '\r')"
  size="$(awk -F': ' 'tolower($1)=="content-length"{print $2}' <<<"$headers" | tail -1)"
  etag="$(awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' <<<"$headers" | tail -1)"
  lm="$(awk -F': ' 'tolower($1)=="last-modified"{print $2}' <<<"$headers" | tail -1)"
  if (( size < 26000000 )); then
    printf '%s\t%s\t%s\t%s\tfail_size\t-\t-\t-\n' "$slot" "$rank" "$day" "$size" >> "$OUT/prescreen.tsv"
    continue
  fi
  W="$TMP/w_$day"; mkdir -p "$W"
  # Serial gate on the first window only, then the remaining 24 windows.
  o=$(( size * 28 / 48 ))
  curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" -r "$o-$((o + 4095))" -o "$W/28" "$url"
  first="$(python3 -I "$RECIPE_DIR/scripts/spkir.py" prescreen --min-frames 1 "$W/28")"
  if [[ "$first" == *'"fail_serial"'* ]]; then
    v="$(python3 -I -c 'import json,sys; r=json.loads(sys.argv[1]); print("fail_serial\t%d\t%s\t-" % (r["frames"], ",".join(r["serials"])))' "$first")"
    printf '%s\t%s\t%s\t%s\t%s\n' "$slot" "$rank" "$day" "$size" "$v" >> "$OUT/prescreen.tsv"
    continue
  fi
  for k in 29 30 31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 0 1 2 3 4; do
    o=$(( size * k / 48 ))
    curl --silent --fail --max-time 60 --retry 3 --user-agent "$UA" -r "$o-$((o + 4095))" -o "$W/$k" "$url" &
    (( k % 6 == 4 )) && wait
  done
  wait || true
  # Re-fetch serially any window that failed in the parallel pass.
  for k in 29 30 31 32 33 34 35 36 37 38 39 40 41 42 43 44 45 46 47 0 1 2 3 4; do
    if [[ ! -s "$W/$k" ]]; then
      o=$(( size * k / 48 ))
      curl --silent --show-error --fail --max-time 60 --retry 3 --user-agent "$UA" -r "$o-$((o + 4095))" -o "$W/$k" "$url"
    fi
  done
  res="$(python3 -I "$RECIPE_DIR/scripts/spkir.py" prescreen "$W"/*)"
  v="$(python3 -I -c 'import json,sys; r=json.loads(sys.argv[1]); print("%s\t%d\t%s\t%s" % (r["verdict"], r["frames"], ",".join(r["serials"]), ",".join(map(str, r["excursions"])) or "-"))' "$res")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$slot" "$rank" "$day" "$size" "$v" >> "$OUT/prescreen.tsv"
  if [[ "$v" == pass* ]]; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$slot" "$day" "$filename" "$size" "$etag" "$lm" "$url" >> "$OUT/sources.tsv"
    done_slot="$slot"
  fi
done < "$TMP/candidates.tsv"
echo "selected $(( $(wc -l < "$OUT/sources.tsv") - 1 )) days" >&2
