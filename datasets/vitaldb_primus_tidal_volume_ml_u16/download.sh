#!/usr/bin/env bash
# Fetch the pinned VitalDB track index snapshot and the 6,018 pinned
# Primus/TV (Draeger Primus measured tidal volume) per-case track objects
# listed in sources.tsv.
# Resumable per file: objects already present with the pinned size and MD5
# are kept; anything else is re-fetched. Re-run after a partial failure.
# Throttled: VITALDB_PARALLEL workers (default 4), each pausing
# VITALDB_DELAY seconds (default 0.1) after every request.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="vitaldb_primus_tidal_volume_ml_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TRACK_DIR="$DOWNLOAD_DIR/tracks"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-vitaldb-primus-tv-download/1.0"
PARALLEL="${VITALDB_PARALLEL:-4}"
DELAY="${VITALDB_DELAY:-0.1}"

TRKS_URL="https://api.vitaldb.net/trks"
TRKS_SIZE=13857879
TRKS_SHA256="6bfda7ac524f2f219673b893e7d62e526c45e8f2daa02c47fc4442e613efd0bd"
TRKS_PATH="$DOWNLOAD_DIR/trks.csv.gz"
EXPECTED_TRACKS=6018
EXPECTED_TRACK_BYTES=45925441
SOURCES_SHA256="70ddfe6108549dc5711afe19b833d86e4d2d7366ce24376d9ff6382fbcc46244"

mkdir -p "$TRACK_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL delay=$DELAY"

actual="$(sha256sum "$RECIPE_DIR/sources.tsv" | awk '{print $1}')"
[[ "$actual" = "$SOURCES_SHA256" ]] || { echo "sources.tsv changed: sha256=$actual" >&2; exit 1; }

# 1. Track index snapshot (caseid,tname,tid), stored as served (gzip bytes).
if [[ -s "$TRKS_PATH" && "$(stat -c %s "$TRKS_PATH")" = "$TRKS_SIZE" ]]; then
  echo "cache_hit trks bytes=$TRKS_SIZE"
else
  echo "fetch trks bytes=$TRKS_SIZE"
  curl --globoff --fail --silent --show-error --location -C - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$TRKS_PATH.part" "$TRKS_URL"
  mv "$TRKS_PATH.part" "$TRKS_PATH"
fi
[[ "$(stat -c %s "$TRKS_PATH")" = "$TRKS_SIZE" ]] || { echo "trks size mismatch" >&2; exit 1; }
actual="$(sha256sum "$TRKS_PATH" | awk '{print $1}')"
[[ "$actual" = "$TRKS_SHA256" ]] || { echo "trks sha256 mismatch: $actual" >&2; rm -f "$TRKS_PATH"; exit 1; }
echo "trks ok sha256=$actual"

# 2. Per-case track objects. Bodies are gzip CSV served from S3/CloudFront
# (gzip bytes whether or not Content-Encoding is sent); curl runs without
# --compressed so the stored bytes equal the S3 object (size =
# Content-Length, MD5 = single-part ETag; both pinned in sources.tsv).
FAIL_LIST="$LOG_DIR/download.failures.$RUN_TS.txt"
: > "$FAIL_LIST"
export TRACK_DIR UA FAIL_LIST DELAY
fetch_one() {
  local caseid="$1" tid="$2" size="$3" md5="$4"
  local name target
  name="$(printf '%04d' "$caseid")_${tid}.csv.gz"
  target="$TRACK_DIR/$name"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size" ]] \
    && [[ "$(md5sum "$target" | cut -c1-32)" = "$md5" ]]; then
    return 0
  fi
  local attempt
  for attempt in 1 2 3 4 5; do
    rm -f "$target.part"
    if curl --globoff --fail --silent --show-error --location \
        --retry 6 --retry-delay 3 --retry-all-errors \
        --connect-timeout 30 --max-time 300 --max-filesize 10000000 \
        --user-agent "$UA" --output "$target.part" "https://api.vitaldb.net/$tid"; then
      sleep "$DELAY"
      if [[ "$(stat -c %s "$target.part")" = "$size" ]] \
        && [[ "$(head -c 2 "$target.part" | od -An -tx1 | tr -d ' \n')" = "1f8b" ]] \
        && [[ "$(md5sum "$target.part" | cut -c1-32)" = "$md5" ]]; then
        mv "$target.part" "$target"
        echo "fetched case=$caseid bytes=$size"
        return 0
      fi
      echo "invalid payload case=$caseid attempt=$attempt bytes=$(stat -c %s "$target.part") head=$(head -c 40 "$target.part" | tr -c '[:print:]' '.')" >&2
    else
      echo "curl failed case=$caseid attempt=$attempt" >&2
    fi
    sleep $((attempt * 3))
  done
  rm -f "$target.part"
  echo "$caseid $tid" >> "$FAIL_LIST"
  return 0
}
export -f fetch_one

tail -n +2 "$RECIPE_DIR/sources.tsv" \
  | xargs -P "$PARALLEL" -n 4 bash -c 'fetch_one "$@"' _

if [[ -s "$FAIL_LIST" ]]; then
  echo "failed cases: $(wc -l < "$FAIL_LIST") (see $FAIL_LIST); re-run to resume" >&2
  exit 1
fi

# 3. Semantic validation of every stored object against sources.tsv and the
# trks snapshot (selection equality, size, MD5, gzip magic, CSV header);
# writes download_ledger.tsv with per-file sha256.
python3 -I "$RECIPE_DIR/scripts/vitaldb_tv.py" check-downloads \
  --sources "$RECIPE_DIR/sources.tsv" \
  --trks "$TRKS_PATH" \
  --track-dir "$TRACK_DIR" \
  --ledger "$DOWNLOAD_DIR/download_ledger.tsv" \
  --expected-tracks "$EXPECTED_TRACKS" \
  --expected-bytes "$EXPECTED_TRACK_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID tracks=$EXPECTED_TRACKS track_bytes=$EXPECTED_TRACK_BYTES trks_bytes=$TRKS_SIZE"
