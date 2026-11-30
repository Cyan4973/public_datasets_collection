#!/usr/bin/env bash
# Fetch the single pinned CMU ARCTIC BDL WAVEGG zip (379,550,478 bytes) from
# festvox.org and validate it semantically (pinned central-directory SHA-256,
# exact member inventory, CRC-32 of every member, COPYING text, WAV headers).
# Resumable: a partial .part file is continued with curl -C -.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="cmu_arctic_bdl_egg_laryngograph_i16"
DOWNLOAD_DIR="$DATA_DIR/downloads/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
URL="http://festvox.org/cmu_arctic/cmu_arctic/orig/cmu_us_bdl_arctic-WAVEGG.zip"
TARGET="$DOWNLOAD_DIR/cmu_us_bdl_arctic-WAVEGG.zip"
EXPECTED_BYTES=379550478
# Whole-file SHA-256, pinned from the first download (2026-11-30). The central
# directory hash and every member CRC-32 are also checked in validate_zip.py.
EXPECTED_ZIP_SHA256="f7576090cd53fa02f5823c3d02932c7dae8303017059133fc5c849bca216be37"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start candidate=$CANDIDATE_ID"

if [[ -f "$TARGET" && "$(stat -c %s "$TARGET")" == "$EXPECTED_BYTES" ]]; then
  echo "cache_hit $TARGET"
else
  rm -f "$TARGET"
  # Liveness: one-byte range GET.
  curl -fsSL --max-time 60 -r 0-0 -o /dev/null "$URL"
  for attempt in 1 2 3; do
    if [[ -f "$TARGET.part" && "$(stat -c %s "$TARGET.part")" -gt "$EXPECTED_BYTES" ]]; then
      rm -f "$TARGET.part"
    fi
    curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --max-filesize 400000000 -o "$TARGET.part" "$URL" || echo "curl attempt $attempt exited $?"
    if [[ -f "$TARGET.part" && "$(stat -c %s "$TARGET.part")" == "$EXPECTED_BYTES" ]]; then
      mv "$TARGET.part" "$TARGET"
      break
    fi
  done
  [[ -f "$TARGET" ]] || { echo "download incomplete" >&2; exit 1; }
fi

if ! python3 -I "$RECIPE_DIR/scripts/validate_zip.py" "$TARGET" "$EXPECTED_ZIP_SHA256"; then
  echo "validation failed; removing $TARGET" >&2
  rm -f "$TARGET"
  exit 1
fi
echo "[$(date -Is)] download done candidate=$CANDIDATE_ID"
