#!/usr/bin/env bash
# Range-download only the first-of-month daily CSV members (local file header +
# deflated bytes) pinned in scripts/members.tsv from the Backblaze Drive Stats
# quarterly zips. The rest of each 0.6-2.1 GB zip is never fetched.
# 83 members, 934,288,493 bytes total. Each range is validated before it is kept:
# HTTP 206, exact Content-Range against the pinned zip size, exact length, local
# header name/length, full raw-deflate inflate, uncompressed size and CRC32 against
# the pinned central-directory entry, and the CSV header prefix.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="backblaze_drivestats_seagate_smart_lba_counters_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
TOOL="$RECIPE_DIR/scripts/bbzip.py"
EXPECTED_MEMBERS=83
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

n_rows="$(tail -n +2 "$MEMBERS" | grep -c .)"
[[ "$n_rows" -eq "$EXPECTED_MEMBERS" ]] || { echo "members.tsv has $n_rows rows, expected $EXPECTED_MEMBERS" >&2; exit 1; }

done_count=0
fetched=0
while IFS=$'\t' read -r member quarter url zip_size zip_member method crc csize usize offset header_len rstart rend rlen; do
  [[ "$member" == "member" ]] && continue
  target="$DOWNLOAD_DIR/$member.member"
  if [[ -f "$target" ]]; then
    if python3 -I "$TOOL" check --members "$MEMBERS" --member "$member" --file "$target" >/dev/null; then
      done_count=$((done_count + 1))
      continue
    fi
    echo "existing $target failed validation; refetching"
    rm -f "$target"
  fi
  part="$target.part"
  hdr="$DOWNLOAD_DIR/$member.headers"
  ok=0
  for attempt in 1 2 3 4 5; do
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if [[ "$have" -gt "$rlen" ]]; then rm -f "$part"; have=0; fi
    if [[ "$have" -lt "$rlen" ]]; then
      # Resume a partial range by requesting only the missing tail of it.
      chunk="$part.chunk"
      rm -f "$chunk" "$hdr"
      curl -fsSL --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        -r "$((rstart + have))-${rend}" -D "$hdr" -o "$chunk" "$url" || true
      code="$(grep -i '^HTTP/' "$hdr" 2>/dev/null | tail -n 1 | awk '{print $2}' || true)"
      cr="$(grep -i '^content-range:' "$hdr" 2>/dev/null | tail -n 1 | tr -d '\r' | awk '{print $3}' || true)"
      if [[ "$code" != "206" || "${cr%-*}" != "$((rstart + have))" || "${cr##*/}" != "$zip_size" ]]; then
        echo "attempt $attempt: $member HTTP '$code' content-range '$cr' (want 206 $((rstart + have))-${rend}/${zip_size})" >&2
        # A mismatched total size means the upstream zip changed: stop instead of mixing versions.
        if [[ -n "$cr" && "${cr##*/}" != "$zip_size" ]]; then echo "upstream zip size changed for $quarter" >&2; exit 1; fi
        rm -f "$chunk"
        sleep 5
        continue
      fi
      # Keep whatever arrived (a stalled transfer resumes from here on the next attempt).
      [[ -f "$chunk" ]] && cat "$chunk" >> "$part" && rm -f "$chunk"
      [[ -f "$part" ]] || : > "$part"
      if [[ "$(stat -c %s "$part")" -lt "$rlen" ]]; then
        echo "attempt $attempt: $member partial $(stat -c %s "$part")/$rlen bytes; resuming" >&2
        continue
      fi
    fi
    if [[ "$(stat -c %s "$part")" -ne "$rlen" ]]; then
      echo "attempt $attempt: $member length $(stat -c %s "$part") != $rlen" >&2
      continue
    fi
    if python3 -I "$TOOL" check --members "$MEMBERS" --member "$member" --file "$part"; then
      ok=1
      break
    fi
    echo "attempt $attempt: $member failed content validation; restarting member" >&2
    rm -f "$part"
  done
  [[ "$ok" == 1 ]] || { echo "failed to fetch $member" >&2; exit 1; }
  mv -f "$part" "$target"
  rm -f "$hdr"
  done_count=$((done_count + 1))
  fetched=$((fetched + rlen))
  echo "[$(date -Is)] $done_count/$EXPECTED_MEMBERS $member ($quarter, $rlen bytes)"
done < "$MEMBERS"

count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name '*.member' | wc -l)"
[[ "$count" -eq "$EXPECTED_MEMBERS" ]] || { echo "expected $EXPECTED_MEMBERS members, found $count" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$done_count fetched_this_run=$fetched"
