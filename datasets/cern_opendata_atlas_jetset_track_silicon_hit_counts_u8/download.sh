#!/usr/bin/env bash
# Range-fetch the HDF5 metadata of /tracks and every 3rd complete compressed
# chunk (915 of 2,743; about 851 MB) of CERN Open Data record 93940,
# mc-flavtag-ttbar-small.h5 (3,055,139,850 bytes, never fetched whole).
#
# Stage 1 walks superblock -> root symbol table -> /tracks object header ->
# chunk B-tree from small range fetches and writes chunk_inventory.tsv (all
# 2,744 chunks, pinned sha256) and selected_chunks.tsv.
# Stage 2 fetches each selected chunk by its B-tree address and size into its
# own file (4 parallel connections). A chunk file is kept only when the server
# answered with the exact Content-Range and the size equals the B-tree entry;
# completed chunks are skipped on re-runs, so an interrupted download resumes.
# Stage 3 inflates every chunk and checks its size and the valid enum.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_atlas_jetset_track_silicon_hit_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
NODE_DIR="$DOWNLOAD_DIR/nodes"
CHUNK_DIR="$DOWNLOAD_DIR/chunks"
RECORD_URL="https://opendata.cern.ch/api/records/93940"
URL="https://opendata.cern.ch/eos/opendata/atlas/datascience/ATLAS-FTAG-2023-05/mc-flavtag-ttbar-small.h5"
TOTAL_BYTES=3055139850
UA="openzl-public-datasets-atlas-jetset/1.0"
PY="python3 -I $RECIPE_DIR/scripts/jetset_tracks.py"
JOBS="${JOBS:-4}"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR" "$NODE_DIR" "$CHUNK_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ ! -s "$DOWNLOAD_DIR/record.json" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --output "$DOWNLOAD_DIR/record.json.part" "$RECORD_URL"
  mv "$DOWNLOAD_DIR/record.json.part" "$DOWNLOAD_DIR/record.json"
fi
python3 -I - "$DOWNLOAD_DIR/record.json" <<'PY'
import json, sys
m = json.load(open(sys.argv[1]))["metadata"]
files = {f["key"]: f for f in m.get("files", m.get("_files", []))}
f = files.get("mc-flavtag-ttbar-small.h5")
assert str(m["recid"]) == "93940" and m["doi"] == "10.7483/OPENDATA.ATLAS.QG8W.TO8P", "record identity"
assert m["type"]["primary"] == "Dataset", "record type"
assert m.get("license", {}).get("attribution") == "CC0-1.0", "record license"
assert f and int(f["size"]) == 3055139850 and f["checksum"] == "adler32:8d7e9098", "file size/checksum"
print("record_ok recid=93940 license=CC0-1.0 file=mc-flavtag-ttbar-small.h5 size=3055139850 checksum=adler32:8d7e9098")
PY

# fetch_range START END OUTPUT: exact byte range into OUTPUT.part, then rename.
# Content-Range (incl. total file size) and byte count are checked; anything
# else is discarded. Stall-based limits only (no --max-time).
fetch_range() {
  local start="$1" end="$2" output="$3"
  local expected=$((end - start + 1))
  if [ -s "$output" ] && [ "$(stat -c %s "$output")" = "$expected" ]; then
    return 0
  fi
  local try
  for try in 1 2 3 4 5 6 7 8; do
    rm -f "$output.part" "$output.hdr"
    if curl --fail --silent --show-error --location \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((expected + 1))" \
        --user-agent "$UA" --range "$start-$end" --dump-header "$output.hdr" \
        --output "$output.part" "$URL"; then
      local cr got
      cr="$(tr -d '\r' < "$output.hdr" | grep -i '^content-range:' | tail -n 1 | sed 's/^[^:]*:[[:space:]]*//')"
      got="$(stat -c %s "$output.part")"
      if [ "$cr" = "bytes $start-$end/$TOTAL_BYTES" ] && [ "$got" = "$expected" ]; then
        rm -f "$output.hdr"
        mv "$output.part" "$output"
        return 0
      fi
      echo "bad range response for $start-$end: content-range='$cr' bytes=$got (try $try)" >&2
    else
      echo "curl failed for $start-$end (try $try)" >&2
    fi
    sleep $((try * 5))
  done
  rm -f "$output.part" "$output.hdr"
  echo "giving up on range $start-$end" >&2
  return 1
}
export -f fetch_range
export URL TOTAL_BYTES UA

# Stage 1: metadata walk.
fetch_range 0 4095 "$NODE_DIR/node_0_4096.bin"
planned=0
for round in $(seq 1 16); do
  set +e
  $PY plan --download-dir "$DOWNLOAD_DIR"
  status=$?
  set -e
  if [ "$status" = 0 ]; then planned=1; break; fi
  [ "$status" = 3 ] || exit "$status"
  while IFS=$'\t' read -r address length; do
    [ "$address" = "address" ] && continue
    [ -n "$address" ] || continue
    fetch_range "$address" "$((address + length - 1))" "$NODE_DIR/node_${address}_${length}.bin"
  done < "$DOWNLOAD_DIR/node_requests.tsv"
  echo "metadata round $round done"
done
[ "$planned" = 1 ] || { echo "metadata walk did not converge" >&2; exit 1; }

if [ "${PLAN_ONLY:-0}" = 1 ]; then
  echo "PLAN_ONLY=1: stopping before chunk fetches"
  exit 0
fi

# Stage 2: selected chunks, one file each, JOBS parallel connections.
total=$(($(wc -l < "$DOWNLOAD_DIR/selected_chunks.tsv") - 1))
echo "[$(date -Is)] fetching $total chunks with $JOBS parallel connections"
tail -n +2 "$DOWNLOAD_DIR/selected_chunks.tsv" \
  | awk -F'\t' -v d="$CHUNK_DIR" '{ printf "%d %d %s/chunk_%04d.bin\n", $4, $4 + $5 - 1, d, $1 }' \
  | xargs -P "$JOBS" -n 3 bash -c 'fetch_range "$1" "$2" "$3" && echo "chunk_ok $(basename "$3") bytes=$(($2 - $1 + 1))"' _
have=$(find "$CHUNK_DIR" -name 'chunk_*.bin' | wc -l)
[ "$have" = "$total" ] || { echo "only $have of $total chunks present" >&2; exit 1; }

# Stage 3: semantic check of every chunk (size = B-tree entry, inflates to
# 2,048 x 40 x 76 bytes, valid enum in {0,1}); writes download_inventory.json.
$PY inventory --download-dir "$DOWNLOAD_DIR"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
