#!/usr/bin/env bash
# Fetch the 13 pinned SEG-Y line members of the USGS Erda 92-2 / 92-4 digitized
# analog boomer data release (doi:10.5066/F7RV0N0X) by exact ZIP byte range
# (never the 1.36 GB / 246 MB archives), validating each against the archive's
# central directory and its SEG-Y structure. Members are kept compressed
# (local header + DEFLATE stream); build.sh inflates them as a stream.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_spcmsc_erda92_digitized_analog_boomer_profile_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
CD_DIR="$DOWNLOAD_DIR/zip_directory"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/erda_segy.py"
SOURCES="$RECIPE_DIR/sources.tsv"

BASE_URL="https://coastal.er.usgs.gov/data-release/doi-F7RV0N0X/data"
METADATA_URL="$BASE_URL/Erda92_metadata.txt"
METADATA_SHA256="cffec8a68c067e1dde30f8e62234f7f91bf676fd27c91a12440feba23858e3ab"
# archive  total_bytes  cd_offset  cd_size  cd_sha256
ARCHIVES=(
  "Erda_SEGY_92-2.zip 1356833617 1356826135 7460 d34a914d95f573672cc249938158d3c1e3e5c6429a1168a211d24b144c5a7c3e"
  "Erda_SEGY_92-4.zip 246026792 246023514 3256 56f78fba7b56726ae71b84ac26ac39a02ffe7a74d317294a4dcb9ead97d367ae"
)
TAIL_BYTES=16384
UA="openzl-public-datasets-usgs-erda92-boomer/1.0"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-12}"

mkdir -p "$DOWNLOAD_DIR" "$MEMBER_DIR" "$CD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$MEMBER_DIR" "$CD_DIR" "$DOWNLOAD_DIR/Erda92_metadata.txt"
  mkdir -p "$MEMBER_DIR" "$CD_DIR"
fi

python3 -I "$HELPER" selftest

# 1. License / provenance: pinned FGDC metadata with its public-domain constraints.
metadata="$DOWNLOAD_DIR/Erda92_metadata.txt"
if [ ! -s "$metadata" ]; then
  rm -f "$metadata.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize 1000000 --user-agent "$UA" \
    --output "$metadata.part" "$METADATA_URL"
  mv "$metadata.part" "$metadata"
fi
python3 -I "$HELPER" check-metadata "$metadata" "$METADATA_SHA256"

# 2. Archive identity: exact total size (Content-Range) and central-directory SHA-256.
derive_args=()
for spec in "${ARCHIVES[@]}"; do
  read -r archive total cd_offset cd_size cd_sha <<< "$spec"
  tail_file="$CD_DIR/$archive.tail"
  headers="$CD_DIR/$archive.tail.headers"
  rm -f "$tail_file.part" "$headers.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize $((TAIL_BYTES + 1024)) --user-agent "$UA" \
    --range "$((total - TAIL_BYTES))-$((total - 1))" \
    --dump-header "$headers.part" --output "$tail_file.part" "$BASE_URL/$archive"
  mv "$headers.part" "$headers"
  mv "$tail_file.part" "$tail_file"
  python3 -I "$HELPER" check-tail "$tail_file" "$headers" "$total" "$cd_offset" "$cd_size" "$cd_sha"
  derive_args+=(--tail "$archive=$tail_file:$total")
done

# 3. The evenly spaced selection re-derived from both directories must equal sources.tsv.
python3 -I "$HELPER" derive "${derive_args[@]}" --sources "$SOURCES" --expect-seg 99

# 4. Resumable exact-range fetch. `curl --range` cannot be combined with
#    `--continue-at -`, so each attempt requests [start + bytes_held, end] into a
#    chunk, validates its 206 Content-Range, and appends it. --max-filesize
#    refuses any response larger than the bytes still needed (e.g. a 200 with
#    the whole archive). Stall detection via --speed-limit/--speed-time only.
fetch_range() {  # url start end dest
  local url="$1" start="$2" end="$3" dest="$4"
  local want=$((end - start + 1)) have from chunk_bytes attempt rc
  local chunk="$dest.chunk" headers="$dest.chunk.headers"
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$dest" ] && have="$(stat -c %s "$dest")"
    [ "$have" -eq "$want" ] && return 0
    if [ "$have" -gt "$want" ]; then
      echo "discarding oversized partial $dest ($have > $want)"
      rm -f "$dest"; have=0
    fi
    from=$((start + have))
    rm -f "$chunk" "$headers"
    rc=0
    curl --fail --silent --show-error --location --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 --max-filesize "$((want - have))" \
      --user-agent "$UA" --range "$from-$end" \
      --dump-header "$headers" --output "$chunk" "$url" || rc=$?
    if [ -s "$chunk" ] && [ -s "$headers" ]; then
      chunk_bytes="$(stat -c %s "$chunk")"
      if python3 -I "$HELPER" check-range "$headers" "$from" "$end" "$chunk_bytes"; then
        cat "$chunk" >> "$dest"
      else
        echo "rejected chunk for $dest (attempt $attempt)"
      fi
    fi
    rm -f "$chunk" "$headers"
    have=0
    [ -f "$dest" ] && have="$(stat -c %s "$dest")"
    [ "$have" -eq "$want" ] && return 0
    echo "attempt $attempt for $(basename "$dest"): curl rc=$rc have=$have/$want; retrying"
    sleep $((attempt < 6 ? attempt * 5 : 30))
  done
  echo "FATAL: could not fetch $(basename "$dest") after $MAX_ATTEMPTS attempts" >&2
  return 1
}

# 5. Per member: fetch [local header, next local header) and validate ZIP framing,
#    DEFLATE end, size, CRC32, SEG-Y format code 3, ns, trace count, no extended
#    textual headers. A validated .zip-range is kept as the build input.
fetched=0
reused=0
declare -A KEEP
while IFS=$'\t' read -r -u 3 archive member lho range_end csize usize crc dt ns traces u8; do
  [ "$archive" = "archive" ] && continue
  KEEP["$member.zip-range"]=1
  dest="$MEMBER_DIR/$member.zip-range"
  ok="$dest.ok"
  if [ -s "$dest" ] && [ -f "$ok" ]; then
    reused=$((reused + 1))
    continue
  fi
  rm -f "$ok"
  partial="$dest.partial"
  echo "[$(date -Is)] fetch $archive/$member bytes=$lho-$range_end ($((range_end - lho + 1)) B)"
  fetch_range "$BASE_URL/$archive" "$lho" "$range_end" "$partial"
  if ! python3 -I "$HELPER" check-member "$partial" "$member" --sources "$SOURCES"; then
    echo "member $member failed validation; removing it so a re-run refetches" >&2
    rm -f "$partial"
    exit 1
  fi
  mv "$partial" "$dest"
  touch "$ok"
  fetched=$((fetched + 1))
done 3< "$SOURCES"

# Remove stale members that are no longer pinned.
for f in "$MEMBER_DIR"/*.zip-range; do
  [ -e "$f" ] || continue
  name="$(basename "$f")"
  if [ -z "${KEEP[$name]:-}" ]; then
    echo "removing unpinned member $name"
    rm -f "$f" "$f.ok"
  fi
done

expected="$(($(wc -l < "$SOURCES") - 1))"
present="$(find "$MEMBER_DIR" -maxdepth 1 -name '*.zip-range' -type f | wc -l)"
if [ "$present" -ne "$expected" ]; then
  echo "FATAL: $present member ranges present, expected $expected" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$fetched reused=$reused members=$present bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
