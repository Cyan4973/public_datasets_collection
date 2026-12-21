#!/usr/bin/env bash
# Fetch the OFR 2002-45 FGDC metadata and the 20 pinned SIS-1000 / Triton ISIS
# chirp SEG-Y line files of USGS field activity 2000-005-FA from the open
# CMGDS directory, resumably, and validate every file's size, ETag, and full
# SEG-Y structure (EBCDIC instrument names, format 3, 263 us, per-trace ns,
# exact consumption) before accepting it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SEGY_DIR="$DOWNLOAD_DIR/segy"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/segy_chirp.py"
SOURCES="$RECIPE_DIR/sources.tsv"

BASE_URL="https://cmgds.marine.usgs.gov/data/2000_005_FA"
METADATA_URL="https://woodshole.er.usgs.gov/openfile/of2002-045/metadata.txt"
METADATA_SHA256="9194465600d5dec0cef0fa973d84f24e93e4cded5ac0a11456e3dc33725d5daf"
UA="openzl-public-datasets-usgs-cmgds-chirp/1.0"
MAX_ATTEMPTS="${MAX_ATTEMPTS:-8}"

mkdir -p "$DOWNLOAD_DIR" "$SEGY_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# 1. Rights / lineage: the OFR 2002-45 FGDC metadata (pinned SHA-256) must
#    still carry the USGS originator / no-use-constraint text and the
#    16-bit-int SEG-Y conversion lineage.
metadata="$DOWNLOAD_DIR/of2002-045_metadata.txt"
if [ ! -s "$metadata" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$metadata.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --max-time 300 --max-filesize 200000 --user-agent "$UA" \
    --output "$metadata.part" "$METADATA_URL"
  mv "$metadata.part" "$metadata"
fi
python3 "$HELPER" check-metadata "$metadata" "$METADATA_SHA256"

# 2. Pinned SEG-Y line files (selection rule: scripts/select_lines.py over
#    inventory.tsv). Each is fetched with resumable curl into a .part file;
#    the response ETag must equal the pinned Apache ETag (size-mtime), the
#    byte size must match, and the full SEG-Y structure is validated.
fetch_file() {  # name size etag
  local name="$1" size="$2" etag="$3"
  local part="$SEGY_DIR/$name.part" headers="$SEGY_DIR/$name.headers"
  local attempt rc have
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then
      echo "discarding oversized partial $part ($have > $size)"
      rm -f "$part"
    fi
    if [ "$have" -eq "$size" ]; then
      return 0
    fi
    rc=0
    curl --fail --silent --show-error --location --connect-timeout 30 \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --continue-at - \
      --user-agent "$UA" --dump-header "$headers" \
      --output "$part" "$BASE_URL/$name" || rc=$?
    if [ -s "$headers" ] && ! grep -qi "^etag: \"$etag\"" "$headers"; then
      echo "FATAL: $name ETag changed upstream (expected \"$etag\"):" >&2
      grep -i '^etag:' "$headers" >&2 || true
      rm -f "$part" "$headers"
      exit 1
    fi
    rm -f "$headers"
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -eq "$size" ]; then
      return 0
    fi
    echo "attempt $attempt for $name: curl rc=$rc have=$have/$size; retrying"
    sleep $((attempt < 6 ? attempt * 5 : 30))
  done
  echo "FATAL: could not fetch $name after $MAX_ATTEMPTS attempts" >&2
  return 1
}

fetched=0
reused=0
: > "$DOWNLOAD_DIR/SHA256SUMS.part"
while IFS=$'\t' read -r -u 3 name stratum line part size ns traces etag last_modified sha256; do
  [ "$name" = "file" ] && continue
  out="$SEGY_DIR/$name"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if result="$(python3 "$HELPER" check-segy "$out" "$size" "$ns" "$traces" "$sha256")"; then
      echo "$result"
      echo "${result##*sha256=}  $name" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
      reused=$((reused + 1))
      continue
    fi
    echo "cached $name failed validation; refetching"
    rm -f "$out"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$SEGY_DIR/$name.part"
  echo "[$(date -Is)] fetch $name size=$size line=$line part=$part ns=$ns traces=$traces"
  fetch_file "$name" "$size" "$etag"
  if ! result="$(python3 "$HELPER" check-segy "$SEGY_DIR/$name.part" "$size" "$ns" "$traces" "$sha256")"; then
    echo "FATAL: $name failed SEG-Y validation; removing it so a re-run refetches" >&2
    rm -f "$SEGY_DIR/$name.part"
    exit 1
  fi
  echo "$result"
  mv "$SEGY_DIR/$name.part" "$out"
  echo "${result##*sha256=}  $name" >> "$DOWNLOAD_DIR/SHA256SUMS.part"
  fetched=$((fetched + 1))
done 3< "$SOURCES"
mv "$DOWNLOAD_DIR/SHA256SUMS.part" "$DOWNLOAD_DIR/SHA256SUMS"

expected="$(($(wc -l < "$SOURCES") - 1))"
present="$(find "$SEGY_DIR" -maxdepth 1 -name '*.segy' -type f | wc -l)"
if [ "$present" -ne "$expected" ]; then
  echo "FATAL: $present SEG-Y files present, expected $expected" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$fetched reused=$reused files=$present bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
