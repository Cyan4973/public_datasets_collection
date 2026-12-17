#!/usr/bin/env bash
# Fetch the pinned 'Partitioned LCL Data.zip' (UK Power Networks Low Carbon
# London smart-meter trial, London Datastore, CC BY 4.0) and validate it.
#
# 1. Licence check: the dataset page's JSON-LD must still declare
#    "license":"https://creativecommons.org/licenses/by/4.0/" and list the
#    partitioned ZIP as a distribution.
# 2. One-byte range probe: total size must be the pinned 795,722,689 bytes
#    (ETag/Last-Modified differences are logged as warnings; content identity
#    is enforced by step 4).
# 3. Resumable curl download (-C -, stall-based abort, no --max-time) into a
#    .part file, renamed when complete.
# 4. Semantic validation: the archive's central directory must equal the
#    pinned members.tsv (168 members, names, CRC32, sizes, offsets); every
#    member must inflate with matching CRC32/size and begin with the expected
#    CSV header. SHA-256 is computed and enforced when PINNED_SHA256 is set.
# The single-CSV ZIP (LCL-FullData.zip) and Tariffs.xlsx are not fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="london_lcl_smart_meter_halfhourly_wh_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PAGE_URL="https://data.london.gov.uk/dataset/smartmeter-energy-use-data-in-london-households"
ZIP_PATH_PART="download/vqm0d/04feba67-f1a3-4563-98d0-f3071e3d56d1/Partitioned%20LCL%20Data.zip"
ZIP_URL="https://data.london.gov.uk/$ZIP_PATH_PART"
ZIP_BYTES=795722689
ZIP_ETAG='"f3e020799f8feae94a2d9036dfae3331-152"'
ZIP_LAST_MODIFIED="2025-10-21T18:46:36.000Z"
PINNED_SHA256="149a6a9c43c622fd0a14b7d11be055665317d3018d9fb7e1043bd51420bfaea5"
OUT="$DOWNLOAD_DIR/Partitioned_LCL_Data.zip"
UA="openzl-public-datasets-lcl/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Licence evidence.
rm -f "$DOWNLOAD_DIR/dataset_page.html.part"
curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 300 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_page.html.part" "$PAGE_URL"
mv "$DOWNLOAD_DIR/dataset_page.html.part" "$DOWNLOAD_DIR/dataset_page.html"
python3 -I - "$DOWNLOAD_DIR/dataset_page.html" "$ZIP_PATH_PART" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
match = re.search(r'"license":"(https://creativecommons\.org/licenses/by/4\.0/)","creator":\{"@type":"Organization","name":"UK Power Networks"\}', text)
if not match:
    raise SystemExit("FATAL: dataset JSON-LD no longer declares CC BY 4.0 with creator UK Power Networks")
if sys.argv[2] not in text and sys.argv[2].replace("/", "\\u002F") not in text:
    raise SystemExit("FATAL: dataset page no longer lists the partitioned ZIP")
print(f"license=ok {match.group(1)} creator='UK Power Networks'")
PY

# 2. Liveness and size probe (one-byte range GET).
probe="$DOWNLOAD_DIR/probe.headers"
curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
  --connect-timeout 60 --max-time 120 --user-agent "$UA" --range 0-0 \
  --dump-header "$probe" --output /dev/null "$ZIP_URL"
total="$(tr -d '\r' < "$probe" | awk 'tolower($1) == "content-range:" { split($3, a, "/"); t = a[2] } END { print t }')"
if [ -z "$total" ]; then
  total="$(tr -d '\r' < "$probe" | awk 'tolower($1) == "content-length:" { t = $2 } END { print t }')"
fi
if [ "$total" != "$ZIP_BYTES" ]; then
  echo "FATAL: upstream size $total != pinned $ZIP_BYTES" >&2
  exit 1
fi
etag="$(tr -d '\r' < "$probe" | awk 'tolower($1) == "etag:" { $1 = ""; sub(/^ /, ""); t = $0 } END { print t }')"
lastmod="$(tr -d '\r' < "$probe" | awk 'tolower($1) == "last-modified:" { t = $2 } END { print t }')"
[ "$etag" = "$ZIP_ETAG" ] || echo "WARNING: ETag $etag differs from pinned $ZIP_ETAG (content is checked against members.tsv)"
[ "$lastmod" = "$ZIP_LAST_MODIFIED" ] || echo "WARNING: Last-Modified $lastmod differs from pinned $ZIP_LAST_MODIFIED"
echo "probe=ok size=$total etag=$etag last_modified=$lastmod"

# 3. Resumable download.
if [ -f "$OUT" ] && [ "$(stat -c %s "$OUT")" != "$ZIP_BYTES" ]; then
  echo "existing $OUT has wrong size; restarting"
  rm -f "$OUT"
fi
if [ ! -f "$OUT" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$OUT"
  part="$OUT.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$ZIP_BYTES" ]; then rm -f "$part"; fi
  ok=0
  for attempt in 1 2 3 4 5 6 7 8; do
    if curl --fail --location --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -C - --output "$part" "$ZIP_URL"; then
      if [ "$(stat -c %s "$part")" = "$ZIP_BYTES" ]; then ok=1; break; fi
    fi
    have="$(stat -c %s "$part" 2>/dev/null || echo 0)"
    echo "attempt $attempt incomplete ($have / $ZIP_BYTES bytes); resuming"
    if [ "$have" -gt "$ZIP_BYTES" ]; then rm -f "$part"; fi
    sleep $((attempt * 20))
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: download did not complete" >&2
    exit 1
  fi
  mv "$part" "$OUT"
fi
echo "archive bytes=$(stat -c %s "$OUT")"

# 4. Semantic validation against the pinned member table.
python3 -I "$RECIPE_DIR/scripts/lcl_zip_members.py" check --zip "$OUT" --pinned "$RECIPE_DIR/members.tsv" \
  --sha256-out "$DOWNLOAD_DIR/Partitioned_LCL_Data.zip.sha256"
sha="$(cat "$DOWNLOAD_DIR/Partitioned_LCL_Data.zip.sha256")"
if [ -n "$PINNED_SHA256" ] && [ "$sha" != "$PINNED_SHA256" ]; then
  echo "FATAL: sha256 $sha != pinned $PINNED_SHA256" >&2
  exit 1
fi
echo "sha256=$sha pinned=${PINNED_SHA256:-<not yet pinned>}"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
