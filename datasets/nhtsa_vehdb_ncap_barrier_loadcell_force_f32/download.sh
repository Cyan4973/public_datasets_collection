#!/usr/bin/env bash
# Fetch the 38 pinned NHTSA NCAP UDS-1992 zips (plus small per-test API
# provenance documents) listed in sources.tsv. Network I/O is curl-only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nhtsa_vehdb_ncap_barrier_loadcell_force_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
ZIP_DIR="$DOWNLOAD_DIR/uds"
API_DIR="$DOWNLOAD_DIR/api"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://nrd.api.nhtsa.dot.gov/nhtsa/vehicle/api/v1"
UA="openzl-public-datasets-nhtsa-vehdb-download/1.0"
EXPECTED_FILES=38
EXPECTED_BYTES=128453840

mkdir -p "$ZIP_DIR" "$API_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  # small JSON API documents; always refreshed, bounded in size and time
  local url="$1" out="$2"
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 300 \
    --max-filesize 20000000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# Test listings used to select NCAP frontal rigid-barrier tests (provenance).
# by-search pages cap near 2,500 rows, so the test-number axis is sharded.
fetch_small "$API/vehicle-database-test-results/by-search?testNoFrom=7000&testNoTo=8999&count=2500" \
  "$API_DIR/search_7000_8999.json"
fetch_small "$API/vehicle-database-test-results/by-search?testNoFrom=9000&testNoTo=11000&count=2500" \
  "$API_DIR/search_9000_11000.json"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'test_no\tfilename\tsize_bytes\tmd5\tsha256\turl\n' > "$plan.part"

count=0
total=0
while IFS=$'\t' read -r test_no _model_year _make _model _lab filename size_bytes md5 _last_modified url; do
  [[ "$test_no" != "test_no" ]] || continue
  # per-test provenance: document URLs and barrier description
  fetch_small "$API/vehicle-documents/test-no/$test_no" "$API_DIR/docs_$test_no.json"
  fetch_small "$API/vehicle-database-test-results/get-barrier-info/$test_no" "$API_DIR/barrier_$test_no.json"

  target="$ZIP_DIR/$filename"
  if [[ -s "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit test=$test_no bytes=$size_bytes"
  else
    echo "fetch test=$test_no bytes=$size_bytes url=$url"
    curl --globoff --fail --location --silent --show-error --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$url"
    mv "$target.part" "$target"
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "FATAL: size mismatch test=$test_no expected=$size_bytes actual=$actual" >&2
    rm -f "$target"
    exit 1
  fi
  if ! printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    echo "FATAL: MD5 (S3 ETag) mismatch test=$test_no" >&2
    rm -f "$target"
    exit 1
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$test_no" "$filename" "$size_bytes" "$md5" "$sha" "$url" >> "$plan.part"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "FATAL: expected $EXPECTED_FILES files, got $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "FATAL: expected $EXPECTED_BYTES bytes, got $total" >&2; exit 1; }
mv "$plan.part" "$plan"

# Semantic validation: API provenance agrees with the pinned list, every zip
# is intact, holds UDS-1992 curves for the right test, and carries the
# Advanced Research load-cell barrier FX channels.
python3 -I -B "$RECIPE_DIR/scripts/validate_download.py" \
  --sources "$RECIPE_DIR/sources.tsv" --download-dir "$DOWNLOAD_DIR" \
  --scripts-dir "$RECIPE_DIR/scripts"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
