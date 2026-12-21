#!/usr/bin/env bash
# Metadata-only discovery that produced scripts/k2_movies.tsv.
#
# Fetches the EMPIAR-10428 data/ autoindex (about 0.96 MB), checks that it holds
# exactly 3119 FoilHole movies listed as 2.1G, picks the 17 bin-centre movies
# (a centre inside the 2018-11-15 dead-sector window, EPU serials 9337-9756, is
# replaced by its nearest eligible neighbour in name order) of
# the name-sorted list, and for each issues one HEAD (exact Content-Length), one
# 1024-byte header range and one 65,536-byte range at the start of frame z = 20.
# The recipe parser validates the header and emits a pin row: slot, listing
# index, file name, size, header SHA-256 and frame-prefix SHA-256. Whole-frame
# SHA-256 pins are filled from the first full download (pin-frames). Total
# transfer is about 2.1 MB. The EBI host intermittently answers 503 or empty
# bodies, so every request is retried and length-checked.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_10428_k2_gain_normalized_counting_frames_f32"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
OUT_DIR="$DATA_ROOT/discovery/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/k2_gain_frames.py"
BASE_URL="https://ftp.ebi.ac.uk/empiar/world_availability/10428/data"
UA="openzl-public-datasets-empiar-discovery/1.0"
CURL=(curl --fail --silent --show-error --location --retry 10 --retry-all-errors --retry-delay 5 --max-time 300 --user-agent "$UA")

mkdir -p "$OUT_DIR/probe" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discovery start dataset=$DATASET_ID"

read -r FILE_SIZE _HDR FRAME_START _FRAME_END _FRAME_BYTES PROBE_BYTES _COUNT < <(python3 "$PY" constants)

# get_exact URL OUT BYTES [RANGE]: retry until exactly BYTES bytes arrive.
get_exact() {
  local url="$1" out="$2" want="$3" range="${4:-}" attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    rm -f "$out"
    if [[ -n "$range" ]]; then
      "${CURL[@]}" --range "$range" --output "$out" "$url" || true
    else
      "${CURL[@]}" --output "$out" "$url" || true
    fi
    [[ -f "$out" && "$(stat -c %s "$out")" == "$want" ]] && return 0
    echo "short or failed response for $(basename "$out") (attempt $attempt); retrying"
    sleep $((attempt * 5))
  done
  echo "ERROR: could not fetch $want bytes for $(basename "$out")" >&2
  exit 1
}

for attempt in 1 2 3 4 5; do
  "${CURL[@]}" --max-filesize 5000000 --output "$OUT_DIR/data_listing.html" "$BASE_URL/" && break
  sleep $((attempt * 10))
done

python3 "$PY" selected "$OUT_DIR/data_listing.html" > "$OUT_DIR/selected.tsv"
[[ "$(wc -l < "$OUT_DIR/selected.tsv")" == "$_COUNT" ]] || { echo "ERROR: selection did not yield $_COUNT movies" >&2; exit 1; }

PINS="$OUT_DIR/k2_movies.tsv"
printf 'slot\tlisting_index\tfile_name\tsize_bytes\theader_sha256\tframe_prefix_sha256\tframe_sha256\n' > "$PINS.part"
while IFS=$'\t' read -r slot index name; do
  size=""
  for attempt in 1 2 3 4 5 6; do
    size="$("${CURL[@]}" --head "$BASE_URL/$name" | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')" || true
    [[ "$size" =~ ^[0-9]+$ ]] && break
    sleep $((attempt * 5))
  done
  [[ "$size" =~ ^[0-9]+$ ]] || { echo "no Content-Length for $name" >&2; exit 1; }
  get_exact "$BASE_URL/$name" "$OUT_DIR/probe/$name.hdr" 1024 0-1023
  get_exact "$BASE_URL/$name" "$OUT_DIR/probe/$name.prefix" "$PROBE_BYTES" "$FRAME_START-$((FRAME_START + PROBE_BYTES - 1))"
  python3 "$PY" probe-row --slot "$slot" --index "$index" --size "$size" --name "$name" \
    --header "$OUT_DIR/probe/$name.hdr" --prefix "$OUT_DIR/probe/$name.prefix" >> "$PINS.part"
done < "$OUT_DIR/selected.tsv"
mv "$PINS.part" "$PINS"
echo "pins written to $PINS ($(($(wc -l < "$PINS") - 1)) movies, file size $FILE_SIZE); copy to $RECIPE_DIR/scripts/k2_movies.tsv"
echo "[$(date -Is)] discovery done dataset=$DATASET_ID"
