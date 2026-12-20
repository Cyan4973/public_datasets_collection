#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run once at authoring time,
# 2026-12-20; not part of the download/build path).
#
# 1. One Cloudnet raw-files API listing (about 1.2 MB of JSON): every hourly
#    12 UTC MiniMPL raw file, i.e.
#      GET /api/raw-files?instrument=minimpl&dateFrom=2023-12-01&dateTo=2026-12-31&filenameSuffix=_12.mpl
#    (2026-12-20: 1048 records, 2023-12-24..2026-12-20, all site neumayer,
#    instrument f997d051-... "AWI MiniMPL", serial 5081, status uploaded).
# 2. scripts/minimpl.py select: weekly slots starting Monday 2024-01-01, last
#    slot starting 2026-12-14; in each slot take the earliest day whose
#    nmYYMMDD_12.mpl is from the pinned instrument and whose size is a whole
#    number (60..120) of 16,163-byte records.  Writes sources.tsv (slot,
#    date, uuid, filename, size, md5).  2026-12-20: 155 slots, 155 files,
#    no empty slot, 4 partial hours (119, 110, 104, 93 records).
# After re-running, update SOURCES_SHA256 in scripts/minimpl.py and the
# manifest totals.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${TMPDIR:-/tmp}/minimpl_discover.$$"
mkdir -p "$WORK"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 600 \
  --user-agent "openzl-public-datasets-cloudnet/1.0" --output "$WORK/listing.json" \
  "https://cloudnet.fmi.fi/api/raw-files?instrument=minimpl&dateFrom=2023-12-01&dateTo=2026-12-31&filenameSuffix=_12.mpl"
PYTHONDONTWRITEBYTECODE=1 python3 -I "$RECIPE_DIR/scripts/minimpl.py" select \
  --listing "$WORK/listing.json" --out "$RECIPE_DIR/sources.tsv"
rm -rf "$WORK"
