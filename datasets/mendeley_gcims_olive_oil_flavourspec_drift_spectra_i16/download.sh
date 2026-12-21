#!/usr/bin/env bash
# Download 21 GC-IMS runs (.mea) of Mendeley Data fr9t5fkkvz version 3
# ("Olive oil geography by GC-IMS analysis", CC BY 4.0) as byte ranges of the
# 3,339,745,846-byte bulk zip, plus its central directory and the dataset
# metadata record (licence evidence):
#   * bytes [3339724110, 3339745846)  -> central directory + EOCD (sha256 pinned)
#   * 21 member spans [local header offset, next local header offset), each
#     = local header + deflate data + 16-byte data descriptor, pinned in
#     scripts/gcims_pins.py (447,274,106 bytes in total)
# The per-file Mendeley endpoint is Cloudflare-blocked for curl, so only the
# public-api bulk zip endpoint is used. It answers 302 to a presigned S3 URL
# that expires, and it intermittently answers 502, so every request goes back
# to the API URL (fresh redirect, never cached) inside a retry loop with
# backoff. Interrupted member transfers resume from the bytes already held.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_gcims_olive_oil_flavourspec_drift_spectra_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MEMBER_DIR="$DOWNLOAD_DIR/members"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$MEMBER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
export PYTHONDONTWRITEBYTECODE=1

ZIP_URL="https://data.mendeley.com/public-api/zip/fr9t5fkkvz/download/3"
META_URL="https://data.mendeley.com/public-api/datasets/fr9t5fkkvz?version=3"
ZIP_SIZE=3339745846
CD_OFFSET=3339724110
MAX_TRIES="${MAX_TRIES:-12}"
UA="openzl-public-datasets-gcims/1.0"
CHECK="$RECIPE_DIR/scripts/gcims_download_check.py"
TAIL="$DOWNLOAD_DIR/fr9t5fkkvz-3.cd_tail.bin"
META="$DOWNLOAD_DIR/dataset_v3.json"

echo "[$(date -Is)] download start dataset=$DATASET_ID"
size_of() { stat -L -c %s "$1"; }
backoff() { sleep $((15 + 3 * $1 > 30 ? 30 : 15 + 3 * $1)); }

# 1. Dataset metadata (identity, DOI, licence). Small; refetched every run.
try=1
while :; do
  if curl --fail --silent --show-error --location --connect-timeout 30 --max-time 120 \
      --max-filesize 5000000 --user-agent "$UA" --output "$META.part" "$META_URL" \
     && python3 -I -B "$CHECK" meta "$META.part"; then
    mv "$META.part" "$META"
    break
  fi
  echo "  metadata attempt $try failed"
  rm -f "$META.part"
  if [ "$try" -ge "$MAX_TRIES" ]; then
    echo "FATAL: metadata record unavailable after $try attempts (re-run later)" >&2
    exit 1
  fi
  backoff "$try"
  try=$((try + 1))
done

# fetch_range START END OUT: fetch zip bytes START..END (inclusive) into OUT,
# appending to OUT.part and resuming from its current length. Each request
# re-resolves the presigned redirect; only bytes from a 206 whose
# Content-Range names exactly the requested start and the pinned zip size
# are kept. MAX_TRIES consecutive attempts without progress are fatal.
fetch_range() {
  local start="$1" end="$2" out="$3" part="$3.part" tmp="$3.chunk" want have from code cr got fails=0
  want=$((end - start + 1))
  touch "$part"
  have="$(size_of "$part")"
  if [ "$have" -gt "$want" ]; then
    echo "  discarding oversized partial $(basename "$part")"; : > "$part"; have=0
  fi
  [ "$have" -gt 0 ] && echo "  resuming $(basename "$out") at byte $have/$want"
  while [ "$have" -lt "$want" ]; do
    from=$((start + have))
    rm -f "$tmp" "$tmp.hdr"
    code="$(curl --silent --show-error --location --globoff \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --range "$from-$end" \
        --dump-header "$tmp.hdr" --output "$tmp" --write-out '%{http_code}' \
        "$ZIP_URL" || true)"
    cr="$(grep -i '^content-range:' "$tmp.hdr" 2>/dev/null | tail -1 | tr -d '\r' | sed 's/^[^:]*: *//' || true)"
    got=0
    [ -f "$tmp" ] && got="$(size_of "$tmp")"
    if [ "$code" = "206" ] && [ "$cr" = "bytes $from-$end/$ZIP_SIZE" ] && [ "$got" -gt 0 ] && [ "$got" -le $((want - have)) ]; then
      cat "$tmp" >> "$part"
      have="$(size_of "$part")"
      fails=0
      [ "$have" -lt "$want" ] && echo "  partial transfer $(basename "$out"): $have/$want bytes, continuing"
    else
      fails=$((fails + 1))
      echo "  range $from-$end attempt $fails failed: http=$code content-range='$cr' bytes=$got"
      if [ "$fails" -ge "$MAX_TRIES" ]; then
        rm -f "$tmp" "$tmp.hdr"
        echo "FATAL: giving up on $(basename "$out") after $fails attempts without progress (re-run to resume)" >&2
        return 1
      fi
      backoff "$fails"
    fi
  done
  rm -f "$tmp" "$tmp.hdr"
  mv "$part" "$out"
}

# 2. Central directory + EOCD (sha256 pinned; the run selection is re-derived
#    from it and must equal the pinned member list).
if [ -f "$TAIL" ] && python3 -I -B "$CHECK" tail "$TAIL" >/dev/null 2>&1; then
  echo "cache_hit file=$(basename "$TAIL")"
else
  rm -f "$TAIL"
  fetch_range "$CD_OFFSET" "$((ZIP_SIZE - 1))" "$TAIL"
fi
if ! python3 -I -B "$CHECK" tail "$TAIL"; then
  echo "FATAL: central directory failed validation; removing it" >&2
  rm -f "$TAIL"
  exit 1
fi

# 3. The 21 selected member spans, each validated (local header, inflate,
#    data descriptor, CRC-32, .mea header and 6939x3150 geometry) before use.
total=0
while read -r idx offset span name; do
  out="$MEMBER_DIR/$name"
  if [ -f "$out" ] && python3 -I -B "$CHECK" member "$out" "$idx" >/dev/null 2>&1; then
    echo "cache_hit file=$name"
  else
    rm -f "$out"
    echo "[$(date -Is)] fetching member $((idx + 1))/21 $name ($span bytes at $offset)"
    fetch_range "$offset" "$((offset + span - 1))" "$out"
    if ! python3 -I -B "$CHECK" member "$out" "$idx"; then
      echo "FATAL: $name failed validation; removing it (re-run to refetch)" >&2
      rm -f "$out"
      exit 1
    fi
  fi
  total=$((total + $(size_of "$out")))
done < <(python3 -I -B "$CHECK" list)

if [ "$total" != "447274106" ]; then
  echo "FATAL: member spans total $total bytes, expected 447274106" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID member_bytes=$total tail_bytes=$(size_of "$TAIL")"
