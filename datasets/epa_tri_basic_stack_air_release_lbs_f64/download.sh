#!/usr/bin/env bash
# EPA TRI Basic Data Files, national (US) CSV for each reporting year 1987-2024.
# Source page: https://www.epa.gov/toxics-release-inventory-tri-program/tri-basic-data-files-calendar-years-1987-present
# Endpoint:    https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download/<YEAR>_US/csv
#
# Server behaviour observed while probing (2026-12-24):
#   - HEAD returns HTTP 500 while GET returns 200, so no HEAD probes are made.
#   - Range requests are ignored (full 200 body every time) and there is no
#     Content-Length, so `curl -C -` cannot resume. Each attempt removes the
#     .part file and refetches the whole year (tens of MB per file); validated
#     files are kept, so re-runs resume per year.
#   - Error bodies are application/json ({"error": ...}); curl --fail rejects
#     the 404 and the validator rejects any JSON/HTML body.
# Each file is accepted only after scripts/tri.py validate passes: the exact pinned
# 127-column header, 127 fields in every record, YEAR equal to the requested year,
# FORM TYPE in {R, A}, UNIT in {Pounds, Grams}, >= 40,000 records, trailing newline.
# The observed size and sha256 are recorded (not fatal: EPA republishes past years
# when facilities revise submissions).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="epa_tri_basic_stack_air_release_lbs_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://data.epa.gov/efservice/downloads/tri/mv_tri_basic_download"
UA="openzl-public-datasets-epa-tri/1.0"
PY=(python3 -I "$RECIPE_DIR/scripts/tri.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL=(curl --fail --silent --show-error --location
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

for year in $("${PY[@]}" years); do
  out="$DOWNLOAD_DIR/tri_basic_${year}_US.csv"
  report="$DOWNLOAD_DIR/tri_basic_${year}_US.validation.json"
  if [ -s "$out" ] && [ -s "$report" ]; then
    echo "  $year: already validated ($(wc -c < "$out" | tr -d ' ') bytes)"
    continue
  fi
  rm -f "$report"
  if [ -s "$out" ] && "${PY[@]}" validate --year "$year" --csv "$out" --report "$report"; then
    continue
  fi
  ok=0
  for attempt in 1 2 3 4; do
    rm -f "$out.part"
    echo "  $year: fetching (attempt $attempt)"
    if "${CURL[@]}" --output "$out.part" "$BASE/${year}_US/csv" \
       && "${PY[@]}" validate --year "$year" --csv "$out.part" --report "$report"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    rm -f "$report"
    echo "warn: $year attempt $attempt failed; retrying" >&2
    sleep $(( attempt * 15 ))
  done
  if [ "$ok" != 1 ]; then
    rm -f "$out.part"
    echo "FATAL: $year: no valid national CSV after 4 attempts" >&2
    exit 1
  fi
done

# Observed sizes and checksums (informational; past years drift on republication).
{
  printf 'year\tsize_bytes\tsha256\trows\n'
  for year in $("${PY[@]}" years); do
    python3 -I -c 'import json,sys; r=json.load(open(sys.argv[1])); print("\t".join(str(r[k]) for k in ("year", "size_bytes", "sha256", "rows")))' \
      "$DOWNLOAD_DIR/tri_basic_${year}_US.validation.json"
  done
} > "$DOWNLOAD_DIR/observed_files.tsv"
cat "$DOWNLOAD_DIR/observed_files.tsv"

echo "downloaded_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
