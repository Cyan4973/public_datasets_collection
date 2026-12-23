#!/usr/bin/env bash
# Authoring-time resolution of the pinned file list (sources.tsv).  Not run by
# download.sh; documented so the selection can be reproduced or refreshed.
#
# 1. GET https://cloudnet.fmi.fi/api/raw-files?instrument=wibs-5 (one JSON
#    array, about 10.7 MB on 2026-12-23: 9,501 records, all from the single
#    instrument "LAPI WIBS-5" uuid 43291806-c31c-4a99-8316-9ae7f410ca28,
#    sites villum (6,228 files, 130 days, 2024-03-26..2024-08-10) and
#    mt-helmos (3,273 files, 71 days, 2024-10-01..2024-12-13)).
# 2. scripts/wibs.py discover keeps records with status "uploaded", size > 0,
#    the pinned instrument uuid/pid/instrumentId, a site in {villum, mt-helmos}
#    and filename date == measurementDate; then, per site, sorts the distinct
#    measurement days and keeps every 6th day (indices 0, 6, 12, ...), taking
#    ALL files of each kept day.  A stride of 6 (not 7) avoids always sampling
#    the same weekday.  Output rows: site, date, uuid, filename, size, md5,
#    sorted by (date, filename).
# 3. The SHA-256 of the resulting sources.tsv is pinned in scripts/wibs.py
#    (SOURCES_SHA256) and checked by download.sh.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d /tmp/wibs5_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 600 \
  --user-agent "openzl-public-datasets-cloudnet/1.0" \
  --output "$TMP/listing.json" "https://cloudnet.fmi.fi/api/raw-files?instrument=wibs-5"
python3 -I "$RECIPE_DIR/scripts/wibs.py" discover --listing "$TMP/listing.json" --out "$RECIPE_DIR/sources.tsv"
sha256sum "$RECIPE_DIR/sources.tsv"
