#!/usr/bin/env bash
# Documents how members.tsv was produced (run once at authoring time; not part
# of the download/build/verify path). Fetches only the last 64 KiB of the
# pinned 'Partitioned LCL Data.zip' (the ZIP central directory) with one range
# GET and writes the 168-member table (name, CRC32, sizes, offsets).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL="https://data.london.gov.uk/download/vqm0d/04feba67-f1a3-4563-98d0-f3071e3d56d1/Partitioned%20LCL%20Data.zip"
ARCHIVE_BYTES=795722689
TAIL_BYTES=65536
WORK="$(mktemp -d /tmp/lcl_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
  --range "$((ARCHIVE_BYTES - TAIL_BYTES))-$((ARCHIVE_BYTES - 1))" \
  --dump-header "$WORK/headers" --output "$WORK/tail.bin" "$URL"
grep -qi "^content-range: bytes $((ARCHIVE_BYTES - TAIL_BYTES))-$((ARCHIVE_BYTES - 1))/$ARCHIVE_BYTES" "$WORK/headers" \
  || { echo "FATAL: unexpected Content-Range" >&2; cat "$WORK/headers" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/lcl_zip_members.py" tail \
  --tail "$WORK/tail.bin" --archive-bytes "$ARCHIVE_BYTES" --out "$RECIPE_DIR/members.tsv"
