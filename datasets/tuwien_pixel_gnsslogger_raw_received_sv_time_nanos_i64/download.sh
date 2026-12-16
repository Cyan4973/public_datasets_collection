#!/usr/bin/env bash
# Download the 84 Android GnssLogger session logs (gnss_log_*.txt) of TU Wien
# research-data record y6gxm-6mg51 (CC-BY-4.0) by exact ZIP byte ranges,
# without fetching the other 515 members (RINEX, NMEA, rover data) of the
# 650,971,340-byte collected_data.zip.
#
# 1. Fetch the record JSON; require record id, cc-by-4.0, public access and the
#    pinned zip size + md5.
# 2. Range-GET the last 128 KiB of the zip (EOCD + 82,530-byte central
#    directory), check the 206 Content-Range, require the central-directory
#    SHA-256 pin, re-derive the member table and require it to equal the
#    pinned members.tsv byte for byte.
# 3. For each member, range-GET [local header offset, next local header - 1]
#    (local header + DEFLATE data), resuming partial files by re-requesting
#    the remaining sub-range (curl cannot combine -C - with an explicit
#    range); every 206 Content-Range is checked before bytes are appended.
#    Then inflate, require the DEFLATE stream to end exactly at the member
#    boundary, the central-directory size and CRC-32, and a GnssLogger
#    v3.1.1.1 Google header. The compressed range is kept (406.7 MB total).
# Re-runs skip members that are complete and valid; FORCE_DOWNLOAD=1 restarts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tuwien_pixel_gnsslogger_raw_received_sv_time_nanos_i64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/gnss_zip.py"
PINNED_TABLE="$RECIPE_DIR/members.tsv"
RECORD_URL="https://researchdata.tuwien.at/api/records/y6gxm-6mg51"
ZIP_URL="https://researchdata.tuwien.at/api/records/y6gxm-6mg51/files/collected_data.zip/content"
ZIP_SIZE=650971340
TAIL_BYTES=131072
CD_SHA256="25bc974aaa1db69168c78e6d5f20321e740a7193b95219d56ded85ee1b928857"
EXPECTED_MEMBERS=84
UA="openzl-public-datasets-tuwien-gnsslogger/1.0"
MAX_ATTEMPTS=12

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$MEMBER_DIR" "$DOWNLOAD_DIR/record.json" "$DOWNLOAD_DIR/zip_tail.bin" "$DOWNLOAD_DIR/zip_tail.headers"
fi
mkdir -p "$MEMBER_DIR"

CURL_COMMON=(--fail --silent --show-error --location --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# 1. Record identity, license and file inventory.
rm -f "$DOWNLOAD_DIR/record.json.part"
curl "${CURL_COMMON[@]}" --retry 10 --retry-delay 5 --retry-all-errors --max-filesize 5000000 \
  --output "$DOWNLOAD_DIR/record.json.part" "$RECORD_URL"
mv "$DOWNLOAD_DIR/record.json.part" "$DOWNLOAD_DIR/record.json"
python3 -I "$TOOL" check-record --record "$DOWNLOAD_DIR/record.json"

# range_get START END OUT : fetch exact inclusive range into OUT, resuming.
range_get() {
  local start="$1" end="$2" out="$3"
  local want=$((end - start + 1)) part="$3.part" attempt=0 have
  touch "$part"
  while :; do
    have=$(stat -c %s "$part")
    if [ "$have" -eq "$want" ]; then break; fi
    if [ "$have" -gt "$want" ]; then echo "oversized partial $part; restarting"; : > "$part"; have=0; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: range $start-$end incomplete after $MAX_ATTEMPTS attempts ($have/$want bytes)" >&2
      return 1
    fi
    local s=$((start + have))
    rm -f "$part.chunk" "$part.headers"
    if ! curl "${CURL_COMMON[@]}" --range "$s-$end" --dump-header "$part.headers" \
        --output "$part.chunk" "$ZIP_URL"; then
      echo "curl attempt $attempt for $s-$end failed; resuming after backoff"
    fi
    if [ -s "$part.chunk" ]; then
      if python3 -I "$TOOL" check-range --headers "$part.headers" --start "$s" --end "$end"; then
        cat "$part.chunk" >> "$part"
      else
        echo "discarding chunk with unexpected Content-Range"
      fi
    fi
    rm -f "$part.chunk" "$part.headers"
    if [ "$(stat -c %s "$part")" -ne "$want" ]; then sleep $((attempt * 5)); fi
  done
  mv "$part" "$out"
}

# 2. Central directory -> member table (must equal the pinned table).
TAIL_START=$((ZIP_SIZE - TAIL_BYTES))
rm -f "$DOWNLOAD_DIR/zip_tail.bin"
range_get "$TAIL_START" "$((ZIP_SIZE - 1))" "$DOWNLOAD_DIR/zip_tail.bin"
python3 -I "$TOOL" derive --tail "$DOWNLOAD_DIR/zip_tail.bin" --out "$DOWNLOAD_DIR/derived_members.tsv" \
  --cd-sha256 "$CD_SHA256"
if ! cmp -s "$DOWNLOAD_DIR/derived_members.tsv" "$PINNED_TABLE"; then
  echo "FATAL: derived member table differs from pinned members.tsv" >&2
  diff "$DOWNLOAD_DIR/derived_members.tsv" "$PINNED_TABLE" | head -20 >&2 || true
  exit 1
fi
echo "member table matches pin ($EXPECTED_MEMBERS members)"

# 3. Member ranges.
fetched=0
cached=0
while IFS=$'\t' read -r member _crc _cs _us _lho start end; do
  IFS=/ read -r _top date dataset phone _file <<< "$member"
  IFS=_ read -r dd mm yyyy <<< "$date"
  out="$MEMBER_DIR/${yyyy}-${mm}-${dd}_${dataset}_${phone}.zipmember"
  want=$((end - start + 1))
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq "$want" ] \
      && python3 -I "$TOOL" check-member --table "$PINNED_TABLE" --member "$member" --range-file "$out" >/dev/null; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  echo "[$(date -Is)] fetch $member bytes=$want"
  range_get "$start" "$end" "$out"
  if ! python3 -I "$TOOL" check-member --table "$PINNED_TABLE" --member "$member" --range-file "$out"; then
    rm -f "$out"
    echo "FATAL: invalid member payload $member (removed; re-run to fetch again)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  sleep 1
done < <(tail -n +2 "$PINNED_TABLE")
echo "members fetched=$fetched cached=$cached"

count="$(find "$MEMBER_DIR" -maxdepth 1 -name '*.zipmember' | wc -l | tr -d ' ')"
if [ "$count" != "$EXPECTED_MEMBERS" ]; then
  echo "FATAL: expected $EXPECTED_MEMBERS members, found $count" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
