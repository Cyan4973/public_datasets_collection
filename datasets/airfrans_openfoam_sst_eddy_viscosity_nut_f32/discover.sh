#!/usr/bin/env bash
# Regenerate selection.tsv from the AirfRANS Dataset.zip metadata (authoring
# aid, not part of the download/build/verify path). Fetches only:
#   - the ZIP64 central directory + end records (bytes 10028357899-end, 709,678 B)
#   - the local header + deflated data of Dataset/manifest.json (42,848 B)
# and derives the 400 selected internal.vtu members (manifest.json splits
# scarce_train then full_test) with their local-header offsets, compressed and
# uncompressed sizes and CRC32 from the central directory.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/airfrans_nut.py"
URL="https://data.isir.upmc.fr/extrality/NeurIPS_2022/Dataset.zip"
WORK="$(mktemp -d /tmp/airfrans_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
export PYTHONDONTWRITEBYTECODE=1

python3 -I "$HELPER" selftest
curl -fsSL --retry 6 --retry-all-errors --connect-timeout 30 --max-time 600 \
  --range 10028357899-10029067576 -D "$WORK/tail.bin.http" -o "$WORK/tail.bin" "$URL"
curl -fsSL --retry 6 --retry-all-errors --connect-timeout 30 --max-time 300 \
  --range 7116041142-7116083989 -D "$WORK/manifest_window.bin.http" -o "$WORK/manifest_window.bin" "$URL"
python3 -I "$HELPER" select --tail "$WORK/tail.bin" --manifest-window "$WORK/manifest_window.bin" \
  > "$RECIPE_DIR/selection.tsv.new"
mv "$RECIPE_DIR/selection.tsv.new" "$RECIPE_DIR/selection.tsv"
echo "wrote $RECIPE_DIR/selection.tsv ($(($(wc -l < "$RECIPE_DIR/selection.tsv") - 1)) members)"
