#!/usr/bin/env bash
# Regenerate scripts/spider_pins.py: fetch the release SHA256SUMS.txt,
# LICENSE.txt and the 57 per-subject directory listings (metadata only, about
# 60 KB) and pin every VPxx/BitalinoGSR.txt by exact size and SHA-256.
# Usage: bash discover.sh > /tmp/spider_pins.py   (review, then copy into scripts/)
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_URL="https://physionet.org/files/ecg-spider-clip/1.0.0"
WORK="$(mktemp -d /tmp/spider_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/listings"
curl -fsSL --retry 5 --max-time 120 -o "$WORK/SHA256SUMS.txt" "$BASE_URL/SHA256SUMS.txt"
curl -fsSL --retry 5 --max-time 120 -o "$WORK/LICENSE.txt" "$BASE_URL/LICENSE.txt"
for vp in $(sed -nE 's#^[0-9a-f]{64} (VP[0-9]{2})/BitalinoGSR\.txt\r?$#\1#p' "$WORK/SHA256SUMS.txt"); do
  curl -fsSL --retry 5 --max-time 120 -o "$WORK/listings/$vp.html" "$BASE_URL/$vp/"
done
python3 -I "$RECIPE_DIR/scripts/spider_discover_pins.py" \
  --sha256sums "$WORK/SHA256SUMS.txt" --listing-dir "$WORK/listings" --license "$WORK/LICENSE.txt"
