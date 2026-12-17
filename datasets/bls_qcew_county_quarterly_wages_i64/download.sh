#!/usr/bin/env bash
# Fetch the pinned BLS QCEW 2024 quarterly by-area CSV zip (414,158,609 bytes)
# with a resumable curl, then validate size, end-of-central-directory, the
# pinned central-directory sha256 (which pins every member's name, size and
# CRC32), the county member count, and a semantic parse of three members.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bls_qcew_county_quarterly_wages_i64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR" "$DL_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

URL="https://data.bls.gov/cew/data/files/2024/csv/2024_qtrly_by_area.zip"
NAME="2024_qtrly_by_area.zip"
SIZE=414158609
# Whole-file sha256 pinned from the first driver download 2026-12-16 (the central
# directory hash checked by qcew.py validate already pins all member CRC32s).
PINNED_SHA256="d42be9780722c6d2ed68cdce3a8ecf2021cee7efe636c7137cdf7daad2040c10"
# BLS asks automated clients to carry contact information
# (https://www.bls.gov/bls/pss.htm). Override with your own contact if needed.
UA="${BLS_USER_AGENT:-openzl-public-datasets-collection/1.0 (+https://github.com/facebook/openzl; reproducible dataset recipe)}"
TARGET="$DL_DIR/$NAME"

echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"
if [[ -f "$TARGET" && "$(stat -c %s "$TARGET")" == "$SIZE" ]]; then
  echo "cache_hit $TARGET"
elif [[ -f "$TARGET.part" && "$(stat -c %s "$TARGET.part")" == "$SIZE" ]]; then
  echo "complete partial found; promoting $TARGET.part"
  mv "$TARGET.part" "$TARGET"
else
  echo "fetch url=$URL -> $TARGET.part (resumable)"
  if ! curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -A "$UA" -o "$TARGET.part" "$URL"; then
    echo "curl failed; partial file kept for resume: $TARGET.part" >&2
    echo "(a 403 means data.bls.gov rejected the User-Agent; set BLS_USER_AGENT to one with contact info)" >&2
    exit 1
  fi
  got="$(stat -c %s "$TARGET.part")"
  if [[ "$got" != "$SIZE" ]]; then
    echo "size mismatch: got $got expected $SIZE" >&2
    exit 1
  fi
  mv "$TARGET.part" "$TARGET"
fi

python3 -I "$RECIPE_DIR/scripts/qcew.py" validate --zip "$TARGET"

sha="$(sha256sum "$TARGET" | cut -d' ' -f1)"
echo "sha256 $sha  $NAME"
printf '%s  %s\n' "$sha" "$NAME" > "$DL_DIR/SHA256SUMS"
if [[ -n "$PINNED_SHA256" && "$sha" != "$PINNED_SHA256" ]]; then
  echo "sha256 mismatch: expected $PINNED_SHA256" >&2
  exit 1
fi
echo "[$(date -Is)] download done bytes=$SIZE"
