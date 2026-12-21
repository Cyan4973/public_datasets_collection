#!/usr/bin/env bash
# How files.tsv was resolved (2026-12-21).  Not run by the pipeline.
#  1. scrape the jnouvs_2001/DATA/<dir>/ listings for *.FIT names;
#  2. keep every perijove observation product UVS_ENG_<sclk>_<yyyyddd>_PnnOBS_V01
#     in an ORBIT-xx directory (69 products, P03-P70 and P74);
#  3. fetch each detached .LBL and record the analog count-rate pointers,
#     ROWS, label size/SHA-256, full-file MD5 and start/stop time;
#  4. (optional) PROBE_DIR holds range-fetched analog tables (<product>.bin,
#     table bytes only) whose SHA-256 is pinned as a spot check (9 products
#     were probed during authoring: P12 P26 P40 P45 P50 P56 P62 P70 P74).
# Scratch goes to DISCOVER_DIR (default /tmp/autocollect/<id>/discover).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nasa_pds_juno_uvs_edr_analog_count_rate_i32"
WORK="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
PROBE_DIR="${PROBE_DIR:-}"
BASE_URL="https://pds-atmospheres.nmsu.edu/PDS/data/jnouvs_2001/DATA"
mkdir -p "$WORK/lbl"
curl -fsS "$BASE_URL/" -o "$WORK/data.html"
: > "$WORK/listing.tsv"
for d in $(sed -n 's/.*href="\(ORBIT-[0-9]*\)\/".*/\1/p' "$WORK/data.html"); do
  curl -fsS "$BASE_URL/$d/" | grep -o 'href="UVS_[^"]*\.FIT"' | sed "s/href=\"\(.*\)\"/$d\t\1/" >> "$WORK/listing.tsv"
done
grep -E '_P[0-9]+OBS_V01\.FIT$' "$WORK/listing.tsv" | while IFS=$'\t' read -r d f; do
  l="${f%.FIT}.LBL"
  [ -s "$WORK/lbl/$l" ] || curl -fsS --retry 3 "$BASE_URL/$d/$l" -o "$WORK/lbl/$l"
done
args=(--listing "$WORK/listing.tsv" --labels "$WORK/lbl" --out "$RECIPE_DIR/files.tsv")
[ -n "$PROBE_DIR" ] && args+=(--probes "$PROBE_DIR")
python3 -I "$RECIPE_DIR/scripts/discover.py" "${args[@]}"
