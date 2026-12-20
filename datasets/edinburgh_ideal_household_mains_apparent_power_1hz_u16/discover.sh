#!/usr/bin/env bash
# Documents how members.tsv was produced (run once at authoring time; not part
# of the download/build/verify contract). Fetches only small ranges:
#   - the last 256 KiB of household_sensors.zip (ZIP64 end records + the
#     1,595-entry central directory),
#   - 1 KiB at each selected member's local header (to pin the exact data
#     offset, since local extra fields can differ from the central ones).
# Scratch goes to a temporary directory; only members.tsv is written into the
# recipe directory.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/ideal_zip.py"
ARCHIVE_URL="https://datashare.ed.ac.uk/server/api/core/bitstreams/32316855-78ab-4279-8543-2992b12d322f/content"
ARCHIVE_BYTES=15863138394
TAIL_BYTES=262144
MODULUS=13
UA="openzl-public-datasets-ideal-mains/1.0"

work="$(mktemp -d /tmp/ideal_discover.XXXXXX)"
trap 'rm -rf "$work"' EXIT
curl --fail --silent --show-error --location --max-time 300 --user-agent "$UA" \
  --range "$((ARCHIVE_BYTES - TAIL_BYTES))-$((ARCHIVE_BYTES - 1))" --output "$work/tail.bin" "$ARCHIVE_URL"
python3 -I "$HELPER" centraldir --tail "$work/tail.bin" --archive-bytes "$ARCHIVE_BYTES" --out "$work/cd.tsv"
python3 -I "$HELPER" select --cd "$work/cd.tsv" --modulus "$MODULUS" --out "$work/selection.tsv"
mkdir -p "$work/hdr"
while IFS=$'\t' read -r home _member lho _rest; do
  [ "$home" = "home" ] && continue
  curl --fail --silent --show-error --location --max-time 120 --user-agent "$UA" \
    --range "$lho-$((lho + 1023))" --output "$work/hdr/home$home.lochdr" "$ARCHIVE_URL"
done < "$work/selection.tsv"
python3 -I "$HELPER" pin --selection "$work/selection.tsv" --headers-dir "$work/hdr" --out "$RECIPE_DIR/members.tsv"
