#!/usr/bin/env bash
# Resolve and pin every USAF RSTN Sagamore Hill 1-second day file of
# 2013-01..2015-05 (DDmonYY.k7o.gz) into sources.tsv. Metadata only: 29 Apache month
# listings plus, per listed file, one 4 KiB head range (first ~150 lines,
# layout checked by scripts/rsp.py probe) and one 8-byte tail range (gzip
# trailer CRC32 + ISIZE, plus the Content-Range total size and Last-Modified).
# No full files are fetched. File names are taken from the listings, never
# constructed (case varies across the archive's years; 2013-2015 are all
# lower-case '.k7o.gz' as of 2026-12-15).
#
# Every listed file must pass the probe (head lines in the 74-character
# 'K7OL' fixed-width layout, ISIZE a multiple of 76), except the five pinned
# upstream-defective files in KNOWN_DEFECTS (written to sources_excluded.tsv);
# any other failure is fatal so that a layout change is noticed instead of
# silently narrowing the scope. 2015-06 onward is out of scope: those files
# use 8-character fields over a full 24 h day.
# The sha256 column is written as '-' and pinned from the first full download.
#
# Usage: bash discover.sh [OUT_TSV]   (default: sources.tsv next to this file)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/sources.tsv}"
HELPER="$RECIPE_DIR/scripts/rsp.py"
BASE="https://www.ngdc.noaa.gov/stp/space-weather/solar-data/solar-features/solar-radio/rstn-1-second/sagamore-hill"
UA="openzl-public-datasets-rstn-rsp/1.0"
TMP="$(mktemp -d /tmp/rstn_rsp_discover.XXXXXX)"
# Successful probe results are cached one file per day name so that a rerun
# after a transient server failure only re-probes the missing days.
CACHE="${DISCOVER_CACHE:-/tmp/rstn_rsp_discover_cache}"
mkdir -p "$CACHE"
trap 'rm -rf "$TMP"' EXIT
export HELPER UA TMP CACHE

curl_small() {
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 120 --user-agent "$UA" "$@"
}
export -f curl_small

: > "$TMP/urls.txt"
for year in 2013 2014 2015; do
  for month in $(seq 1 12); do
    # From 2015-06 the NCEI files switch to 8-character fields over a full
    # 24 h day (84-byte lines, 86400 per day): a different layout and regime.
    [ "$year" -eq 2015 ] && [ "$month" -gt 5 ] && continue
    mm="$(printf '%02d' "$month")"
    listing="$TMP/listing_${year}_$mm.html"
    curl_small --output "$listing" "$BASE/$year/$mm/"
    python3 -I "$HELPER" parse-listing --html "$listing" --year "$year" --month "$month" \
      | while read -r name; do echo "$BASE/$year/$mm/$name"; done >> "$TMP/urls.txt"
  done
done
echo "listed $(wc -l < "$TMP/urls.txt") day files" >&2

# probe_one URL: up to 5 attempts; writes "$CACHE/<name>.probe" (one TSV line
# name, url, OK|BAD, ...) only when the probe ran to completion.
probe_one() {
  local url="$1" name tag attempt result
  name="$(basename "$url")"
  [ -s "$CACHE/$name.probe" ] && grep -q $'\tOK\t' "$CACHE/$name.probe" && return 0
  tag="$TMP/$name"
  for attempt in 1 2 3 4 5; do
    rm -f "$tag.head" "$tag.hdr" "$tag.tail"
    if curl_small --range 0-4095 --output "$tag.head" "$url" \
       && curl_small --range -8 --dump-header "$tag.hdr" --output "$tag.tail" "$url" \
       && result="$(python3 -I "$HELPER" probe --name "$name" --head-bin "$tag.head" \
                    --tail-bin "$tag.tail" --tail-headers "$tag.hdr")"; then
      printf '%s\t%s\t%s\n' "$name" "$url" "$result" > "$CACHE/$name.probe.tmp"
      mv "$CACHE/$name.probe.tmp" "$CACHE/$name.probe"
      rm -f "$tag.head" "$tag.hdr" "$tag.tail"
      return 0
    fi
    echo "probe attempt $attempt failed for $name" >&2
    sleep $((attempt * 10))
  done
  echo "probe gave up on $name" >&2
  return 0
}
export -f probe_one

xargs -P 4 -n 1 bash -c 'probe_one "$0"' < "$TMP/urls.txt"

: > "$TMP/probes.tsv"
missing=0
while read -r url; do
  f="$CACHE/$(basename "$url").probe"
  if [ -s "$f" ]; then cat "$f" >> "$TMP/probes.tsv"; else echo "no probe result: $url" >&2; missing=$((missing + 1)); fi
done < "$TMP/urls.txt"
if [ "$missing" -ne 0 ]; then
  echo "FATAL: $missing days could not be probed (transient server errors?); rerun to resume" >&2
  exit 1
fi
# Upstream-defective files, excluded by name with the observed defect. Each
# must still fail the probe; anything else that fails is fatal.
declare -A KNOWN_DEFECTS=(
  [14mar13.k7o.gz]="empty gzip member (32-byte file, ISIZE 0)"
  [25jun13.k7o.gz]="payload is 4,147,472 NUL bytes (no lines)"
  [26jun13.k7o.gz]="payload is 4,256,456 NUL bytes (no lines)"
  [27jun13.k7o.gz]="payload is 4,168,220 NUL bytes (no lines)"
  [29may15.k7o.gz]="empty gzip member (32-byte file, ISIZE 0)"
)
printf 'filename\turl\tprobe_result\treason\n' > "$TMP/excluded.tsv"
: > "$TMP/ok.tsv"
bad=0
while IFS=$'\t' read -r name url status rest; do
  if [ "$status" = "OK" ]; then
    if [ -n "${KNOWN_DEFECTS[$name]:-}" ]; then
      echo "FATAL: $name is listed as defective but now passes the probe; update KNOWN_DEFECTS" >&2
      bad=1
    fi
    printf '%s\t%s\t%s\t%s\n' "$name" "$url" "$status" "$rest" >> "$TMP/ok.tsv"
  elif [ -n "${KNOWN_DEFECTS[$name]:-}" ]; then
    printf '%s\t%s\t%s\t%s\n' "$name" "$url" "$rest" "${KNOWN_DEFECTS[$name]}" >> "$TMP/excluded.tsv"
  else
    echo "FATAL: probe failure: $name $status $rest" >&2
    bad=1
  fi
done < "$TMP/probes.tsv"
[ "$bad" -eq 0 ] || exit 1
if [ "$(($(wc -l < "$TMP/excluded.tsv") - 1))" -ne "${#KNOWN_DEFECTS[@]}" ]; then
  echo "FATAL: not every KNOWN_DEFECTS file was listed and probed" >&2
  exit 1
fi

python3 - "$TMP/ok.tsv" "$OUT.tmp" "$HELPER" <<'EOF'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("rsp", sys.argv[3])
rsp = importlib.util.module_from_spec(spec); spec.loader.exec_module(rsp)
rows = []
for line in open(sys.argv[1], encoding="utf-8"):
    name, url, ok, size, lm, crc, isize, lines = line.rstrip("\n").split("\t")
    rows.append((rsp.name_to_date(name).isoformat(), name, url, size, lm, crc, isize, lines, "-"))
rows.sort()
dates = [r[0] for r in rows]
if len(set(dates)) != len(dates):
    sys.exit("FATAL: more than one file for a date")
with open(sys.argv[2], "w", encoding="utf-8") as fh:
    fh.write("\t".join(rsp.SOURCE_COLUMNS) + "\n")
    for r in rows:
        fh.write("\t".join(r) + "\n")
print(f"{len(rows)} days, {sum(int(r[3]) for r in rows)} gz bytes, {sum(int(r[6]) for r in rows)} decompressed bytes, "
      f"{sum(int(r[7]) for r in rows)} lines", file=sys.stderr)
EOF
mv "$OUT.tmp" "$OUT"
cp "$TMP/excluded.tsv" "$(dirname "$OUT")/sources_excluded.tsv"
echo "wrote $OUT and sources_excluded.tsv" >&2
