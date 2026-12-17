#!/usr/bin/env bash
# Download bounded gzip prefixes of the 27 pinned NCLT Hokuyo session tarballs.
#
# Each <date>_hokuyo.tar.gz (official NCLT S3 bucket) starts with the member
# <date>/hokuyo_30m.bin (UTM-30LX scans); hokuyo_4m.bin (URG-04LX, a different
# sensor) follows it and is never fetched. The recipe keeps a fixed window of
# 16,000 complete scans centred on the middle scan of each session log, so only
# the gzip prefix that decompresses past the end of that window is needed:
#   1. self-test the parser on synthetic tarballs
#   2. one-byte range GET: 206, Content-Range total and ETag must match the pins
#      in sessions.tsv (same S3 object as on 2026-12-16)
#   3. range GET bytes 0..guess-1 (guess = 0.75 x the uncompressed fraction),
#      then extend in 4 MiB range GETs until the decompressed stream covers the
#      window; every response must be 206 at the expected offset with the
#      pinned ETag; interrupted transfers resume from the current .part size
#   4. validate: first tar member must be '<date>/hokuyo_30m.bin' with the
#      pinned size and a valid header checksum; window scans must have strictly
#      increasing utime and range codes within 20000..40000
#   5. trim the prefix to the minimal 4 KiB-granular byte count that covers the
#      window (deterministic), record size + SHA-256 in a receipt, rename
# Nothing is extracted to disk.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="umich_nclt_hokuyo_utm30lx_range_scans_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/nclt_hokuyo.py"
SESSIONS="$RECIPE_DIR/sessions.tsv"
BASE_URL="https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/hokuyo_data"
STEP=$((4 * 1024 * 1024))
MAX_FAILURES=20
UA="openzl-public-datasets-nclt-hokuyo/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" self-test

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

n_done=0
total_bytes=0
while IFS=$'\t' read -r session tar_bytes etag last_modified member_bytes _rest <&3; do
  [ "$session" = "session" ] && continue
  [ -z "$session" ] && continue
  url="$BASE_URL/${session}_hokuyo.tar.gz"
  final="$DOWNLOAD_DIR/${session}_hokuyo.prefix.tar.gz"
  part="$final.part"
  receipt="$DOWNLOAD_DIR/${session}_hokuyo.receipt.json"
  hdr="$DOWNLOAD_DIR/${session}.headers"
  echo "[$(date -Is)] session=$session tar_bytes=$tar_bytes member_bytes=$member_bytes"

  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$final" "$part" "$receipt"
  fi
  if [ -s "$final" ] && [ -s "$receipt" ]; then
    if python3 -I "$TOOL" check-receipt --prefix "$final" --receipt "$receipt" \
        --session "$session" --member-bytes "$member_bytes"; then
      n_done=$((n_done + 1)); total_bytes=$((total_bytes + $(file_size "$final")))
      continue
    fi
    echo "cached prefix failed its receipt; re-validating it"
    mv "$final" "$part"
    rm -f "$receipt"
  fi

  # Liveness + object identity.
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --range 0-0 --user-agent "$UA" --dump-header "$hdr" --output /dev/null "$url"
  python3 -I "$TOOL" check-headers --headers "$hdr" --start 0 --size "$tar_bytes" --etag "$etag"

  read -r total_scans start_scan need guess < <(python3 -I "$TOOL" plan --member-bytes "$member_bytes" --tar-bytes "$tar_bytes")
  if [ -z "${guess:-}" ]; then echo "ERROR: plan failed for $session"; exit 1; fi
  echo "plan total_scans=$total_scans start_scan=$start_scan need_uncompressed=$need first_target=$guess"
  target="$guess"
  failures=0
  while :; do
    have="$(file_size "$part")"
    if [ "$have" -gt "$tar_bytes" ]; then
      echo "partial file larger than the object ($have > $tar_bytes); restarting"
      rm -f "$part"; have=0
    fi
    if [ "$have" -lt "$target" ]; then
      chunk="$part.chunk"
      rm -f "$chunk"
      set +e
      # No curl --retry here: curl would discard the bytes of the failed
      # attempt; this loop resumes from the current .part size instead.
      curl --fail --silent --show-error --location \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --range "${have}-$((target - 1))" --user-agent "$UA" \
        --dump-header "$hdr" --output "$chunk" "$url"
      rc=$?
      set -e
      if [ -s "$chunk" ]; then
        # Only bytes from a 206 response at offset $have of the pinned object are kept.
        if python3 -I "$TOOL" check-headers --headers "$hdr" --start "$have" --size "$tar_bytes" --etag "$etag"; then
          cat "$chunk" >> "$part"
        fi
      fi
      rm -f "$chunk"
      if [ "$rc" -ne 0 ] || [ "$(file_size "$part")" -lt "$target" ]; then
        failures=$((failures + 1))
        echo "range GET incomplete (curl rc=$rc, have=$(file_size "$part"), target=$target, failure $failures/$MAX_FAILURES)"
        if [ "$failures" -ge "$MAX_FAILURES" ]; then
          echo "ERROR: too many failed range GETs for $session"; exit 1
        fi
        sleep 10
        continue
      fi
    fi
    set +e
    python3 -I "$TOOL" coverage --prefix "$part" --session "$session" --member-bytes "$member_bytes"
    rc=$?
    set -e
    if [ "$rc" -eq 0 ]; then
      break
    elif [ "$rc" -ne 10 ]; then
      echo "ERROR: prefix validation failed for $session"; exit 1
    fi
    if [ "$(file_size "$part")" -ge "$tar_bytes" ]; then
      echo "ERROR: whole object fetched but the window is not covered for $session"; exit 1
    fi
    target=$(( $(file_size "$part") + STEP ))
    [ "$target" -gt "$tar_bytes" ] && target="$tar_bytes"
  done

  python3 -I "$TOOL" finalize --prefix "$part" --session "$session" --member-bytes "$member_bytes" \
    --tar-bytes "$tar_bytes" --etag "$etag" --receipt "$receipt"
  mv "$part" "$final"
  n_done=$((n_done + 1)); total_bytes=$((total_bytes + $(file_size "$final")))
done 3< "$SESSIONS"

if [ "$n_done" -ne 27 ]; then
  echo "ERROR: expected 27 sessions, validated $n_done"; exit 1
fi
echo "[$(date -Is)] download complete sessions=$n_done prefix_bytes_total=$total_bytes"
