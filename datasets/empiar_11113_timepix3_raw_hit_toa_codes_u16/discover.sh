#!/usr/bin/env bash
# Documents how scripts/tpx3_files.tsv was resolved. Not part of the acquisition
# path: download.sh only reads the committed pins.
#
# 1. Fetch the Apache autoindex of EMPIAR-11113 data/timepix3 (2,975 .tpx3 files,
#    32 grid-square groups frame_<square>-A_<acq>_<hh>_<mm>_<ss>_000000.tpx3).
# 2. Select deterministically: within each grid-square group sorted by the
#    running acquisition number <acq>, take positions floor((2k+1)*n/6) for
#    k = 0, 1, 2 (three evenly spaced files per group, 96 in total).
# 3. For each selected file, one-byte range GET (-L) to pin the full size (from
#    Content-Range) and the ETag.
#
# Usage: bash discover.sh [OUT_TSV]   (default: scripts/tpx3_files.tsv)
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$RECIPE_DIR/scripts/tpx3_files.tsv}"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/11113/data/timepix3"
UA="openzl-public-datasets-acquisition/1.0"
WORK="$(mktemp -d /tmp/empiar_11113_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

for attempt in 1 2 3 4 5 6 7 8; do
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 300 \
    --user-agent "$UA" -o "$WORK/listing.html" "$BASE_URL/" && break
  sleep $((attempt * 5))
done
[[ -s "$WORK/listing.html" ]] || { echo "ERROR: no listing" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/tpx3_toa.py" select "$WORK/listing.html" > "$WORK/selected.txt"
printf '# name\tsize_bytes\tetag\n' > "$WORK/out.tsv"
while read -r name; do
  ok=0
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    rm -f "$WORK/h" "$WORK/b"
    if curl -fsSL --max-time 120 --range 0-0 --user-agent "$UA" -D "$WORK/h" -o "$WORK/b" "$BASE_URL/$name"; then
      total="$(tr -d '\r' < "$WORK/h" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); v=a[2]} END{print v}')"
      etag="$(tr -d '\r' < "$WORK/h" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
      if [[ -n "$total" && -n "$etag" && "$(head -c 1 "$WORK/b")" == "T" ]]; then ok=1; break; fi
    fi
    sleep $((attempt * 3))
  done
  (( ok )) || { echo "ERROR: could not pin $name" >&2; exit 1; }
  printf '%s\t%s\t%s\n' "$name" "$total" "$etag" >> "$WORK/out.tsv"
  echo "pinned $name $total $etag" >&2
done < "$WORK/selected.txt"
mv "$WORK/out.tsv" "$OUT"
echo "wrote $OUT ($(grep -vc '^#' "$OUT") files)" >&2
