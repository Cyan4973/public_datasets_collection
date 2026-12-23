#!/usr/bin/env bash
# Fetch the pinned NCEI NOS hydrographic survey GEODAS xyz files (sources.tsv:
# every H04001-H10000 survey whose GEODAS/<H>.xyz.gz answered HTTP 200 at
# discovery time) into $DATA_DIR/downloads/<id>/xyz/, plus the NCEI ISO record
# of one survey for a rights check. Sequential, polite (small delay), retried.
# Complete validated files are skipped on re-runs. A pinned file that now
# answers 404 is recorded as 'missing' (tolerated up to MAX_MISSING), never
# silently fabricated. Every payload must gunzip and start with the GEODAS
# header 'survey_id,lat,long,depth,quality_code,active'.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_nos_hydro_survey_geodas_sounding_depth_dm_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
XYZ_DIR="$DOWNLOAD_DIR/xyz"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=4348
EXPECTED_BYTES=339296332
SOURCES_SHA256="fa8e23e93c8a01d043b79e881cc58a42a90b519be791759c2b2f29deefa175b2"
MAX_MISSING="${MAX_MISSING:-50}"
MAX_DRIFT="${MAX_DRIFT:-50}"
HEADER="survey_id,lat,long,depth,quality_code,active"
ISO_URL="https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.nos.h08001-h10000:H09000/xml"
UA="openzl-public-datasets-nos-hydro-download/1.0"
CURL=(curl --silent --show-error --location --retry 8 --retry-delay 5 --retry-all-errors
      --connect-timeout 30 --speed-limit 1024 --speed-time 60 --user-agent "$UA")

mkdir -p "$XYZ_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Pin sanity: the survey list must be the reviewed one.
n_files=$(($(wc -l < "$SOURCES") - 1))
n_bytes=$(awk -F'\t' 'NR>1{s+=$3}END{printf "%d", s}' "$SOURCES")
[[ "$n_files" == "$EXPECTED_FILES" && "$n_bytes" == "$EXPECTED_BYTES" ]] || {
  echo "sources.tsv changed: files=$n_files bytes=$n_bytes" >&2; exit 1; }
[[ "$(sha256sum "$SOURCES" | cut -d' ' -f1)" == "$SOURCES_SHA256" ]] || {
  echo "sources.tsv sha256 differs from the pinned list" >&2; exit 1; }
echo "pinned list ok: $n_files files, $n_bytes bytes"

# Rights check: NCEI ISO record of survey H09000 (same template for all NOS surveys).
"${CURL[@]}" --fail --max-time 120 --output "$DOWNLOAD_DIR/iso_H09000.xml.part" "$ISO_URL"
mv "$DOWNLOAD_DIR/iso_H09000.xml.part" "$DOWNLOAD_DIR/iso_H09000.xml"
for needle in "Distribution liability: NOAA and NCEI make no warranty" "Not to be used for navigation" \
              "National Ocean Service" "H09000"; do
  grep -q -F "$needle" "$DOWNLOAD_DIR/iso_H09000.xml" || {
    echo "rights check failed: ISO record lacks '$needle'" >&2; exit 1; }
done
if grep -q -i -E "non-?commercial|all rights reserved|proprietary|copyright" "$DOWNLOAD_DIR/iso_H09000.xml"; then
  echo "rights check failed: ISO record mentions a restriction" >&2; exit 1
fi
echo "rights check ok: ISO H09000 carries liability / not-for-navigation text only"

# Liveness: one-byte range GET on the first pinned file.
first_url=$(awk -F'\t' 'NR==2{print $6}' "$SOURCES")
curl --fail --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness ok url=$first_url"

valid_payload() {  # gzip must be intact and the first line must be the GEODAS header
  local f="$1" line
  gzip -t "$f" 2>/dev/null || return 1
  line=$(gzip -dc "$f" | head -n 1 | tr -d '\r') || true
  [[ "$line" == "$HEADER" ]]
}

drift=0; missing=0; failed=0; done_n=0
: > "$DOWNLOAD_DIR/missing.tsv.part"
# Fields are re-emitted with a non-whitespace separator: tab is an IFS
# whitespace character, so an empty column (e.g. H09482 has no survey year)
# would otherwise collapse and shift the URL into the wrong variable.
while IFS='|' read -r sid size url; do
  [[ -n "$sid" && -n "$size" && "$url" == https://* ]] || { echo "bad sources row: $sid" >&2; exit 1; }
  out="$XYZ_DIR/$sid.xyz.gz"
  if [[ -f "$out" ]]; then done_n=$((done_n + 1)); continue; fi
  ok=0
  for attempt in 1 2 3; do
    code=$("${CURL[@]}" --max-time 600 --max-filesize 50000000 --output "$out.part" \
           --write-out '%{http_code}' "$url") || code="ERR"
    if [[ "$code" == "404" ]]; then ok=2; break; fi
    if [[ "$code" != "200" ]]; then
      echo "HTTP $code for $sid (attempt $attempt)"; rm -f "$out.part"; sleep 10; continue
    fi
    if ! valid_payload "$out.part"; then
      echo "invalid GEODAS payload: $sid (attempt $attempt)"; rm -f "$out.part"; sleep 5; continue
    fi
    got=$(stat -c %s "$out.part")
    if [[ "$got" != "$size" ]]; then
      echo "DRIFT $sid pinned=$size got=$got"; drift=$((drift + 1))
    fi
    ok=1; break
  done
  if [[ "$ok" == 1 ]]; then
    mv "$out.part" "$out"; done_n=$((done_n + 1))
    if (( done_n % 100 == 0 )); then echo "[$(date -Is)] files_done=$done_n"; fi
  elif [[ "$ok" == 2 ]]; then
    rm -f "$out.part"; echo "MISSING (404) $sid $url"
    printf '%s\t404\n' "$sid" >> "$DOWNLOAD_DIR/missing.tsv.part"; missing=$((missing + 1))
  else
    rm -f "$out.part"; echo "FAILED $sid $url" >&2; failed=$((failed + 1))
  fi
  sleep 0.2
done < <(awk -F'\t' 'NR>1{print $1"|"$3"|"$6}' "$SOURCES")
mv "$DOWNLOAD_DIR/missing.tsv.part" "$DOWNLOAD_DIR/missing.tsv"

echo "files_done=$done_n missing_404=$missing failed=$failed drift=$drift"
[[ "$failed" == 0 ]] || { echo "download incomplete: $failed files failed (re-run to resume)" >&2; exit 1; }
[[ "$missing" -le "$MAX_MISSING" ]] || { echo "too many pinned files now 404: $missing" >&2; exit 1; }
[[ "$drift" -le "$MAX_DRIFT" ]] || { echo "too many size drifts: $drift" >&2; exit 1; }

# Final ledger in sources.tsv order: ok files with size + SHA-256, or missing.
{
  printf 'survey_id\tstatus\tpinned_size\tsize\tsha256\n'
  while IFS='|' read -r sid size; do
    f="$XYZ_DIR/$sid.xyz.gz"
    if [[ -f "$f" ]]; then
      valid_payload "$f" || { echo "invalid payload $f" >&2; exit 1; }
      printf '%s\tok\t%s\t%s\t%s\n' "$sid" "$size" "$(stat -c %s "$f")" "$(sha256sum "$f" | cut -d' ' -f1)"
    else
      printf '%s\tmissing\t%s\t0\t-\n' "$sid" "$size"
    fi
  done < <(awk -F'\t' 'NR>1{print $1"|"$3}' "$SOURCES")
} > "$DOWNLOAD_DIR/download_manifest.tsv.part"
mv "$DOWNLOAD_DIR/download_manifest.tsv.part" "$DOWNLOAD_DIR/download_manifest.tsv"
echo "total_bytes=$(du -sb "$XYZ_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
