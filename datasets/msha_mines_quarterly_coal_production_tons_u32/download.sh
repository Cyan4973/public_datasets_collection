#!/usr/bin/env bash
# Fetch MSHA Open Government Data MinesProdQuarterly.zip (operator quarterly
# employment/production reports, ~54.4 MB, refreshed weekly upstream) with
# resumable curl, then validate it semantically: a readable zip with the single
# member MinesProdQuarterly.txt, full-inflate CRC check, the exact pinned
# header, > 2,000,000 data lines, the row policy of the recipe on every line,
# and 1,500-12,000 kept coal extraction rows for every CAL_YR 2000-2025.
# Upstream publishes no checksum and replaces the file weekly, so no sha256 is
# pinned; the HTTP Last-Modified/ETag/Content-Length and the local sha256 are
# recorded next to the download.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="msha_mines_quarterly_coal_production_tons_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

URL="https://arlweb.msha.gov/OpenGovernmentData/DataSets/MinesProdQuarterly.zip"
TARGET="$DL_DIR/MinesProdQuarterly.zip"
PART="$TARGET.part"
HDRS="$DL_DIR/upstream_headers.txt"
MIN_SIZE=20000000
MAX_SIZE=500000000
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

validate() {
  python3 -I "$RECIPE_DIR/scripts/msha.py" validate --zip "$1"
}

if [[ -f "$TARGET" ]] && validate "$TARGET"; then
  echo "cache_hit $TARGET (valid; delete it to refresh from upstream)"
else
  rm -f "$TARGET"
  # Current upstream metadata (small HEAD request).
  curl -fsSIL --retry 5 --retry-delay 5 --max-time 120 "$URL" > "$HDRS.new"
  tr -d '\r' < "$HDRS.new" | grep -i -E '^(HTTP/|content-length|last-modified|etag)' || true
  size="$(tr -d '\r' < "$HDRS.new" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  lastmod="$(tr -d '\r' < "$HDRS.new" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  if [[ -z "$size" || "$size" -lt "$MIN_SIZE" || "$size" -gt "$MAX_SIZE" ]]; then
    echo "implausible Content-Length '$size' (expected $MIN_SIZE..$MAX_SIZE)" >&2
    exit 1
  fi
  # A partial from an older weekly version must not be resumed.
  if [[ -f "$PART" ]]; then
    prev="$(cat "$PART.lastmod" 2>/dev/null || true)"
    if [[ "$prev" != "$lastmod" || "$(stat -c %s "$PART")" -gt "$size" ]]; then
      echo "discarding stale partial (was '$prev', upstream now '$lastmod')"
      rm -f "$PART"
    fi
  fi
  printf '%s\n' "$lastmod" > "$PART.lastmod"
  if [[ ! -f "$PART" || "$(stat -c %s "$PART")" != "$size" ]]; then
    echo "fetch $URL -> $PART (resumable, $size bytes, Last-Modified $lastmod)"
    if ! curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 -o "$PART" "$URL"; then
      echo "curl failed; partial kept for resume" >&2
      exit 1
    fi
  fi
  got="$(stat -c %s "$PART")"
  if [[ "$got" != "$size" ]]; then
    echo "size mismatch: got $got expected $size" >&2
    exit 1
  fi
  if ! validate "$PART"; then
    echo "payload failed validation; discarding $PART (re-run to fetch afresh)" >&2
    rm -f "$PART" "$PART.lastmod"
    exit 1
  fi
  mv "$PART" "$TARGET"
  rm -f "$PART.lastmod"
  mv "$HDRS.new" "$HDRS"
fi

(cd "$DL_DIR" && sha256sum MinesProdQuarterly.zip > SHA256SUMS)
echo "sha256 (upstream publishes none; recorded for provenance):"
cat "$DL_DIR/SHA256SUMS"
[[ -f "$HDRS" ]] && tr -d '\r' < "$HDRS" | grep -i -E '^(last-modified|etag|content-length)' || true
echo "[$(date -Is)] download done bytes=$(stat -L -c %s "$TARGET")"
