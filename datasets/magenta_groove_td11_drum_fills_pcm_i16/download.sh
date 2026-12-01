#!/usr/bin/env bash
# Download the 646 drum-fill WAV members of the Magenta Groove MIDI Dataset
# v1.0.0 (Google LLC, CC BY 4.0) by exact ZIP byte ranges, without fetching
# the 5,111,599,714-byte groove-v1.0.0.zip.
#
# 1. Range-GET the last 64 KiB; require HTTP 206 with total 5,111,599,714 and
#    the pinned ETag / x-goog-generation / Last-Modified (detects a
#    re-uploaded archive); parse the ZIP64 end records and require the pinned
#    central directory location (offset 5,111,313,275, 286,341 bytes, 2,315
#    entries).
# 2. Range-GET the exact central directory and check its pinned SHA-256.
# 3. Derive the fill selection (every '*_fill_*.wav' member) and the evidence
#    members (groove/LICENSE, README, info.csv) and require byte equality with
#    the pinned selection.tsv / evidence_members.tsv.
# 4. Fetch the three evidence members; require the CC BY 4.0 licence text and
#    that info.csv lists exactly the 646 selected fill WAVs.
# 5. For each fill: range-GET local header + DEFLATE data (the member's span
#    up to the next local header; no data descriptors), inflate, require the
#    exact stream end, CRC-32 and size from the central directory and a
#    RIFF/WAVE fmt of (PCM 1, 2 ch, 44100 Hz, 176400 B/s, align 4, 16 bit).
# Re-runs keep validated WAVs (per-member files); FORCE_DOWNLOAD=1 restarts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="magenta_groove_td11_drum_fills_pcm_i16"
ZIP_URL="https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0.zip"
ZIP_SIZE=5111599714
TAIL_BYTES=65536
EXPECTED_MEMBERS=646
UA="openzl-public-datasets-groove-fills/1.0"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/zip_directory"
EVIDENCE_DIR="$DOWNLOAD_DIR/evidence"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
WAV_DIR="$DOWNLOAD_DIR/wav"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/groove_zip.py"
SELECTION="$RECIPE_DIR/selection.tsv"
EVIDENCE_TABLE="$RECIPE_DIR/evidence_members.tsv"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

tool() { python3 -I "$TOOL" "$@"; }

# range_get START END OUT HEADERS: exact inclusive byte range of the archive.
# Both bounds must be integers inside the archive and the transfer is capped
# at the range length, so a malformed range can never pull the whole zip.
range_get() {
  local start="$1" end="$2" out="$3" headers="$4"
  if ! [[ "$start" =~ ^[0-9]+$ && "$end" =~ ^[0-9]+$ ]] \
     || [ "$end" -lt "$start" ] || [ "$end" -ge "$ZIP_SIZE" ] \
     || [ $((end - start + 1)) -gt 16000000 ]; then
    echo "FATAL: refusing range '$start-$end'" >&2
    exit 1
  fi
  rm -f "$out.part" "$headers.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-all-errors --retry-delay 5 --retry-max-time 1800 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((end - start + 1 + 1024))" --user-agent "$UA" \
    --range "$start-$end" --dump-header "$headers.part" --output "$out.part" "$ZIP_URL"
  mv "$headers.part" "$headers"
  mv "$out.part" "$out"
}

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$META_DIR" "$EVIDENCE_DIR" "$RANGE_DIR" "$WAV_DIR"
fi
mkdir -p "$META_DIR" "$EVIDENCE_DIR" "$RANGE_DIR" "$WAV_DIR"

# Liveness + archive identity: always refetch the 64 KiB tail.
range_get "$((ZIP_SIZE - TAIL_BYTES))" "$((ZIP_SIZE - 1))" "$META_DIR/tail.bin" "$META_DIR/tail.headers"
cd_range="$(tool check-tail --tail "$META_DIR/tail.bin" --headers "$META_DIR/tail.headers" --tail-bytes "$TAIL_BYTES")"
cd_start="${cd_range%%$'\t'*}"
cd_end="${cd_range##*$'\t'}"
echo "archive identity ok; central directory bytes $cd_start-$cd_end"

if [ -s "$META_DIR/cd.bin" ] && [ -s "$META_DIR/cd.headers" ] \
   && tool check-cd --cd "$META_DIR/cd.bin" --headers "$META_DIR/cd.headers" >/dev/null 2>&1; then
  echo "cache_hit central_directory"
else
  range_get "$cd_start" "$cd_end" "$META_DIR/cd.bin" "$META_DIR/cd.headers"
fi
tool check-cd --cd "$META_DIR/cd.bin" --headers "$META_DIR/cd.headers"

tool derive --cd "$META_DIR/cd.bin" \
  --selection-out "$META_DIR/derived_selection.tsv" --evidence-out "$META_DIR/derived_evidence.tsv"
tool compare --derived "$META_DIR/derived_selection.tsv" --pinned "$SELECTION"
tool compare --derived "$META_DIR/derived_evidence.tsv" --pinned "$EVIDENCE_TABLE"

# Evidence members (licence, README, metadata table).
while IFS=$'\t' read -r member _lho start end _rest; do
  out="$EVIDENCE_DIR/$(basename "$member")"
  range_get "$start" "$end" "$RANGE_DIR/evidence.range" "$RANGE_DIR/evidence.headers"
  tool extract --table "$EVIDENCE_TABLE" --member "$member" \
    --headers "$RANGE_DIR/evidence.headers" --range-file "$RANGE_DIR/evidence.range" --out "$out"
  rm -f "$RANGE_DIR/evidence.range" "$RANGE_DIR/evidence.headers"
done < <(tail -n +2 "$EVIDENCE_TABLE")
tool evidence --evidence-dir "$EVIDENCE_DIR" --selection "$SELECTION"

# Fill WAV members.
tool final-check --prune --selection "$SELECTION" --wav-dir "$WAV_DIR"
fetched=0
cached=0
while IFS=$'\t' read -r member _lho start end _method _csize usize _crc; do
  out="$WAV_DIR/${member#groove/}"
  if [ -s "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$usize" ]; then
    cached=$((cached + 1))
    continue
  fi
  range_get "$start" "$end" "$RANGE_DIR/member.range" "$RANGE_DIR/member.headers"
  tool extract --table "$SELECTION" --member "$member" \
    --headers "$RANGE_DIR/member.headers" --range-file "$RANGE_DIR/member.range" --out "$out"
  rm -f "$RANGE_DIR/member.range" "$RANGE_DIR/member.headers"
  fetched=$((fetched + 1))
  if [ $((fetched % 50)) -eq 0 ]; then echo "progress fetched=$fetched cached=$cached"; fi
done < <(tail -n +2 "$SELECTION")
rmdir "$RANGE_DIR" 2>/dev/null || true
echo "members fetched=$fetched cached=$cached"

tool final-check --selection "$SELECTION" --wav-dir "$WAV_DIR"
count="$(find "$WAV_DIR" -type f -name '*.wav' | wc -l | tr -d ' ')"
if [ "$count" != "$EXPECTED_MEMBERS" ]; then
  echo "FATAL: expected $EXPECTED_MEMBERS WAV members, found $count" >&2
  exit 1
fi
du -sb "$DOWNLOAD_DIR" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
