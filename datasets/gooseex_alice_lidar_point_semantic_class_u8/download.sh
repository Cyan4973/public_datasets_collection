#!/usr/bin/env bash
# Range-fetch 631 pinned GOOSE-Ex 3D ALICE label members (+ LICENSE, CHANGELOG,
# goose_label_mapping.csv) from gooseEx_3d_train.zip and gooseEx_3d_val.zip.
#
# The archives (9.5 GB and 853 MB) are never downloaded whole. The script
#   1. fetches each archive's tail (central directory + end records; the train
#      tail includes the ZIP64 end record and locator), checks 206/Content-Range/
#      ETag, entry counts and metadata CRCs, and checks that the pinned
#      sources.tsv equals the selection re-derived from the live directories;
#   2. asks scripts/gooseex_zip.py for the member fetches still needed (members
#      whose stored payload is missing or invalid), then fetches one exact byte
#      range per member (local header + name + local extra + deflate data),
#      validates it (name, method, sizes, exact range end, inflate, CRC32, whole
#      uint32 words, every semantic key < 64) and keeps only the payload:
#      the raw deflate stream for labels, the inflated file for metadata.
#
# Resumability: one stored file per member; re-runs skip members whose stored
# payload is already valid. Every byte-range transfer goes to a .part file; an
# interrupted transfer is resumed by requesting only the missing sub-range
# [start + bytes_already_on_disk, end] and appending it. (`curl -C -` is NOT
# used with --range: curl 7.76 lets -C - replace the requested range, which
# would stream the rest of the multi-GB archive.) Stalls are bounded with
# --speed-limit/--speed-time, never --max-time; --max-filesize refuses any
# response larger than the requested sub-range.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gooseex_alice_lidar_point_semantic_class_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TAIL_DIR="$DOWNLOAD_DIR/tails"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
ZIPTOOL="$RECIPE_DIR/scripts/gooseex_zip.py"
UA="openzl-public-datasets-gooseex-alice-labels/1.0"
CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --connect-timeout 60 --speed-limit 1024 --speed-time 120 --user-agent "$UA")
PAUSE_SECONDS="${PAUSE_SECONDS:-0.25}"  # politeness delay between member requests

declare -A URL=(
  [train]="https://goose-dataset.de/storage/gooseEx_3d_train.zip"
  [val]="https://goose-dataset.de/storage/gooseEx_3d_val.zip"
)
declare -A SIZE=([train]=9490330615 [val]=853249779)
declare -A ETAG=([train]='"671b8199-235aaf3f7"' [val]='"671b8112-32db8ef3"')
declare -A TAIL_START=([train]=9488875664 [val]=853106477)

mkdir -p "$TAIL_DIR" "$RANGE_DIR" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# fetch_range SPLIT START END DEST HEADERS
# Resumable exact byte-range fetch into DEST (via DEST.part). HEADERS receives
# the response headers of the last (sub-)range request.
fetch_range() {
  local split="$1" start="$2" end="$3" dest="$4" hdr="$5"
  local want=$((end - start + 1)) part="$4.part" chunk="$4.chunk" have from attempt
  for attempt in 1 2 3 4 5 6; do
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$want" ]; then rm -f "$part"; have=0; fi
    [ "$have" -eq "$want" ] && break
    from=$((start + have))
    rm -f "$chunk" "$hdr"
    curl "${CURL_COMMON[@]}" --range "$from-$end" --max-filesize "$((end - from + 1 + 1024))" \
      --dump-header "$hdr" --output "$chunk" "${URL[$split]}" < /dev/null || true
    if [ -s "$chunk" ] && [ -s "$hdr" ] \
       && tr -d '\r' < "$hdr" | grep -qiE "^content-range: bytes $from-$end/${SIZE[$split]}\$" \
       && tr -d '\r' < "$hdr" | grep -qiF "etag: ${ETAG[$split]}"; then
      cat "$chunk" >> "$part"   # bytes of the requested sub-range, in order (possibly partial)
    elif [ -s "$hdr" ]; then
      echo "range response rejected split=$split range=$from-$end" >&2
      tr -d '\r' < "$hdr" | grep -iE "^(HTTP|content-range|etag|content-length)" >&2 || true
    fi
    rm -f "$chunk"
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    [ "$have" -eq "$want" ] && break
    echo "resume split=$split range=$start-$end have=$have/$want attempt=$attempt" >&2
    sleep $((attempt * 10))
  done
  have=0
  [ -f "$part" ] && have=$(stat -c %s "$part")
  if [ "$have" -ne "$want" ]; then
    return 1
  fi
  mv "$part" "$dest"
}

python3 -I "$ZIPTOOL" self-test

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$TAIL_DIR" "$DOWNLOAD_DIR/labels" "$DOWNLOAD_DIR/meta"
  mkdir -p "$TAIL_DIR" "$DOWNLOAD_DIR/meta"
fi

for split in train val; do
  # Liveness, size, ETag and range support: one-byte range GET.
  live_headers="$RANGE_DIR/$split.liveness.headers"
  curl "${CURL_COMMON[@]}" --range 0-0 --max-filesize 1024 --dump-header "$live_headers" \
    --output /dev/null "${URL[$split]}"
  if ! tr -d '\r' < "$live_headers" | grep -qiE "^content-range: bytes 0-0/${SIZE[$split]}\$" \
     || ! tr -d '\r' < "$live_headers" | grep -qiF "etag: ${ETAG[$split]}"; then
    echo "FATAL: $split archive size/ETag changed or byte ranges unsupported" >&2
    tail -n 20 "$live_headers" >&2
    exit 1
  fi
  rm -f "$live_headers"
  echo "liveness=ok split=$split archive_bytes=${SIZE[$split]} etag=${ETAG[$split]}"

  # Archive tail: central directory and end records.
  tail_file="$TAIL_DIR/${split}_tail.bin"
  tail_headers="$TAIL_DIR/${split}_tail.headers"
  tail_end=$((SIZE[$split] - 1))
  if [ ! -s "$tail_file" ] || [ ! -s "$tail_headers" ] \
     || [ "$(stat -c %s "$tail_file")" != "$((tail_end - TAIL_START[$split] + 1))" ]; then
    rm -f "$tail_file"
    if ! fetch_range "$split" "${TAIL_START[$split]}" "$tail_end" "$tail_file" "$tail_headers"; then
      echo "FATAL: could not fetch the $split archive tail" >&2
      exit 1
    fi
  fi
  echo "tail=ok split=$split bytes=$(stat -c %s "$tail_file")"
done

python3 -I "$ZIPTOOL" check-tail --tail-dir "$TAIL_DIR" --sources "$SOURCES"

plan_file="$RANGE_DIR/plan.tsv"
python3 -I "$ZIPTOOL" plan --tail-dir "$TAIL_DIR" --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR" > "$plan_file"
total=$(wc -l < "$plan_file")
echo "labels_pinned=$(($(wc -l < "$SOURCES") - 1)) fetches_needed=$total"

done_count=0
while IFS=$'\t' read -r kind split member start end out; do
  dest="$DOWNLOAD_DIR/$out"
  mkdir -p "$(dirname "$dest")"
  range_file="$RANGE_DIR/$(basename "$out").zip-range"
  headers_file="$RANGE_DIR/$(basename "$out").headers"
  ok=0
  for attempt in 1 2 3; do
    rm -f "$range_file" "$dest.part"
    if fetch_range "$split" "$start" "$end" "$range_file" "$headers_file" \
      && python3 -I "$ZIPTOOL" extract --kind "$kind" --split "$split" --member "$member" \
        --tail-dir "$TAIL_DIR" --sources "$SOURCES" --range-file "$range_file" \
        --headers "$headers_file" --out "$dest.part" < /dev/null; then
      mv "$dest.part" "$dest"
      ok=1
      break
    fi
    echo "retry member=$(basename "$member") attempt=$attempt" >&2
    rm -f "$range_file.part"
    sleep $((attempt * 10))
  done
  rm -f "$range_file" "$headers_file"
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch a valid payload for $member" >&2
    exit 1
  fi
  done_count=$((done_count + 1))
  if [ $((done_count % 25)) = 0 ] || [ "$done_count" = "$total" ]; then
    echo "progress fetched=$done_count/$total last=$(basename "$member")"
  fi
  sleep "$PAUSE_SECONDS"
done < "$plan_file"

python3 -I "$ZIPTOOL" check-payloads --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR" | tail -n 5
rm -rf "$RANGE_DIR"
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
