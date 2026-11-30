#!/usr/bin/env bash
# Fetch the 189 pinned ApRES3 burst files (Attenuator1 = 27 dB regime, every
# 10th burst by timestamp from 2019-03-15 09:37 to 2020-06-25) out of
# PANGAEA 972062 79NG_ApRES3_2018_2020.zip (3,954,445,615 bytes) by exact byte
# ranges, without downloading the whole archive (~257.6 MB fetched in total).
#
# 1. PANGAEA ?format=textfile metadata: must state CC-BY-4.0 and the
#    2018-2020 folder description (6 h interval, 20 chirps).
# 2. One-byte range GET to trigger tape staging. PANGAEA answers HTTP 503
#    ("loading from tape", Retry-After) while the archive is staged; every
#    range request below waits patiently on 503, honouring Retry-After, within
#    a total tape-wait budget (TAPE_WAIT_BUDGET seconds, default 4 h).
# 3. Tail range (central directory + EOCD, 345,861 bytes): pinned SHA-256; the
#    selection is re-derived from it and must equal the committed members.tsv.
# 4. One range per member (local header + DEFLATE data + data descriptor,
#    ending right before the next member). Every response must be HTTP 206
#    with the exact Content-Range and the pinned ETag; every member must
#    inflate to its central-directory size and CRC-32 and start with an ApRES
#    '*** Burst Header ***'. Validated members are kept across re-runs.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_79ng_apres3_fmcw_chirp_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ZIPPY="$RECIPE_DIR/scripts/apres_zip.py"
PINNED="$RECIPE_DIR/members.tsv"
UA="openzl-public-datasets-acquisition/1.0"
ARCHIVE_URL="https://download.pangaea.de/dataset/972062/files/79NG_ApRES3_2018_2020.zip"
META_URL="https://doi.pangaea.de/10.1594/PANGAEA.972062?format=textfile"
ARCHIVE_BYTES=3954445615
CD_OFFSET=3954099754
EXPECTED_MEMBERS=189
EXPECTED_RANGE_BYTES=257196991
TAPE_WAIT_BUDGET="${TAPE_WAIT_BUDGET:-14400}"
tape_waited=0

mkdir -p "$DOWNLOAD_DIR" "$RANGE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$ZIPPY" selftest
python3 -I "$RECIPE_DIR/scripts/apres_build.py" selftest

# range_get START END OUT HDR: HTTP range GET with patient 503 (tape) handling.
range_get() {
  local start="$1" end="$2" out="$3" hdr="$4"
  local want=$((end - start + 1)) attempt=0 rc code ra
  while :; do
    rm -f "$out.part" "$hdr.part"
    rc=0
    code="$(curl --silent --show-error --location --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --max-filesize "$((want + 65536))" \
      --user-agent "$UA" --range "$start-$end" \
      --dump-header "$hdr.part" --output "$out.part" --write-out '%{http_code}' \
      "$ARCHIVE_URL")" || rc=$?
    if [ "$rc" = 0 ] && [ "$code" = 206 ]; then
      mv "$hdr.part" "$hdr"
      mv "$out.part" "$out"
      return 0
    fi
    if [ "$code" = 503 ]; then
      ra="$(grep -i '^retry-after:' "$hdr.part" 2>/dev/null | tail -n 1 | tr -dc '0-9' || true)"
      [ -n "$ra" ] || ra=60
      [ "$ra" -ge 15 ] || ra=15
      [ "$ra" -le 600 ] || ra=600
      if [ $((tape_waited + ra)) -gt "$TAPE_WAIT_BUDGET" ]; then
        echo "FATAL: archive still staging from tape after ${tape_waited}s (budget ${TAPE_WAIT_BUDGET}s); re-run later" >&2
        rm -f "$out.part" "$hdr.part"
        exit 75
      fi
      echo "HTTP 503 (PANGAEA tape staging) for bytes $start-$end; waiting ${ra}s (waited ${tape_waited}s so far)"
      sleep "$ra"
      tape_waited=$((tape_waited + ra))
      continue
    fi
    attempt=$((attempt + 1))
    echo "range $start-$end failed: curl rc=$rc http=$code (attempt $attempt)"
    if [ "$attempt" -ge 8 ]; then
      rm -f "$out.part" "$hdr.part"
      echo "FATAL: giving up on bytes $start-$end of $ARCHIVE_URL" >&2
      exit 1
    fi
    sleep $((attempt * attempt * 10))
  done
}

# 1. License / description.
rm -f "$DOWNLOAD_DIR/PANGAEA.972062.txt.part"
curl --fail --silent --show-error --location --retry 8 --retry-delay 10 --retry-all-errors \
  --connect-timeout 60 --max-time 300 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/PANGAEA.972062.txt.part" "$META_URL"
mv "$DOWNLOAD_DIR/PANGAEA.972062.txt.part" "$DOWNLOAD_DIR/PANGAEA.972062.txt"
python3 -I "$ZIPPY" check-license "$DOWNLOAD_DIR/PANGAEA.972062.txt"

# 2. Trigger / wait for tape staging with a one-byte range.
range_get 0 0 "$DOWNLOAD_DIR/stage_probe.bin" "$DOWNLOAD_DIR/stage_probe.headers"
python3 -I "$ZIPPY" check-headers "$DOWNLOAD_DIR/stage_probe.headers" 0 0
if [ "$(head -c 1 "$DOWNLOAD_DIR/stage_probe.bin")" != "P" ]; then
  echo "FATAL: archive does not start with a ZIP signature" >&2
  exit 1
fi
echo "archive online: $ARCHIVE_BYTES bytes, pinned ETag ok"

# 3. Central directory: pinned hash, re-derived selection == members.tsv.
range_get "$CD_OFFSET" "$((ARCHIVE_BYTES - 1))" "$DOWNLOAD_DIR/zip_tail.bin" "$DOWNLOAD_DIR/zip_tail.headers"
python3 -I "$ZIPPY" check-headers "$DOWNLOAD_DIR/zip_tail.headers" "$CD_OFFSET" "$((ARCHIVE_BYTES - 1))"
python3 -I "$ZIPPY" select "$DOWNLOAD_DIR/zip_tail.bin" "$DOWNLOAD_DIR/selection.tsv"
python3 -I "$ZIPPY" compare "$DOWNLOAD_DIR/selection.tsv" "$PINNED"

member_count=$(($(wc -l < "$PINNED") - 1))
range_total="$(awk -F'\t' 'NR > 1 { s += $7 } END { print s }' "$PINNED")"
if [ "$member_count" != "$EXPECTED_MEMBERS" ] || [ "$range_total" != "$EXPECTED_RANGE_BYTES" ]; then
  echo "FATAL: pinned table has $member_count members / $range_total bytes" >&2
  exit 1
fi

# Only declared members may live in the range directory.
shopt -s nullglob
for f in "$RANGE_DIR"/*; do
  base="$(basename "$f")"
  stem="${base%%.*}"
  if ! grep -qF "/${stem}.DAT"$'\t' "$PINNED"; then
    echo "removing unpinned $base"
    rm -f "$f"
  fi
done
shopt -u nullglob

# 4. Member ranges.
fetched=0
cached=0
n=0
while IFS=$'\t' read -r -u 3 seq member _ts _lho rstart rend _rbytes _cs _us _crc; do
  [ "$seq" = "seq" ] && continue
  n=$((n + 1))
  stem="$(basename "$member" .DAT)"
  out="$RANGE_DIR/$stem.zipmember"
  hdr="$RANGE_DIR/$stem.headers"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$ZIPPY" check-member "$out" "$PINNED" "$member" >/dev/null 2>&1; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $stem failed validation; refetching"
    rm -f "$out" "$hdr"
  fi
  ok=0
  for attempt in 1 2 3; do
    range_get "$rstart" "$rend" "$out" "$hdr"
    if python3 -I "$ZIPPY" check-headers "$hdr" "$rstart" "$rend" \
      && python3 -I "$ZIPPY" check-member "$out" "$PINNED" "$member"; then
      ok=1
      break
    fi
    echo "member $stem attempt $attempt failed validation; retrying"
    rm -f "$out" "$hdr"
    sleep $((attempt * 20))
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: could not fetch a valid range for $member" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  if [ $((n % 20)) = 0 ]; then echo "progress $n/$EXPECTED_MEMBERS"; fi
done 3< "$PINNED"

python3 -I "$ZIPPY" check-set "$RANGE_DIR" "$PINNED"
echo "fetched=$fetched cached=$cached tape_waited=${tape_waited}s"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
