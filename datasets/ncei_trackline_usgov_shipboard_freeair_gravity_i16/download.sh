#!/usr/bin/env bash
# Fetch the NCEI trackline survey table (pinned SHA-256) and the 208 pinned
# US-federal MGD77T cruise files (sources.tsv, 332,527,675 bytes) into
# $DATA_DIR/downloads/<id>/. Resumable: complete files are skipped, partial
# .part files are resumed with curl -C -. Also performs a rights check against
# the NCEI ISO collection record G00129.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncei_trackline_usgov_shipboard_freeair_gravity_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
M77T_DIR="$DOWNLOAD_DIR/m77t"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=208
EXPECTED_BYTES=332527675
MAX_DRIFT="${MAX_DRIFT:-5}"
SURVEY_URL="https://www.ngdc.noaa.gov/mgg/trk/survey_tables.zip"
SURVEY_SHA256="79627fd3525ddfff3d3706a7fac6131bd04451e11d489c69a6aba9b3b20e2c78"
SURVEY_SIZE=11109244
ISO_URL="https://data.noaa.gov/metaview/page?xml=NOAA/NESDIS/NGDC/Collection//iso/xml/G00129.xml&view=getDataView&header=none"
UA="openzl-public-datasets-trackline-download/1.0"
CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 30 --speed-limit 1024 --speed-time 120
      --user-agent "$UA")

mkdir -p "$M77T_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Pin sanity: the cruise list itself must be the reviewed one.
n_files=$(($(wc -l < "$SOURCES") - 1))
n_bytes=$(awk -F'\t' 'NR>1{s+=$5}END{printf "%d", s}' "$SOURCES")
[[ "$n_files" == "$EXPECTED_FILES" && "$n_bytes" == "$EXPECTED_BYTES" ]] || {
  echo "sources.tsv changed: files=$n_files bytes=$n_bytes" >&2; exit 1; }

# Rights check: NCEI ISO record G00129 (Marine Trackline Geophysical Database).
"${CURL[@]}" --max-time 120 --output "$DOWNLOAD_DIR/iso_G00129.html.part" "$ISO_URL"
mv "$DOWNLOAD_DIR/iso_G00129.html.part" "$DOWNLOAD_DIR/iso_G00129.html"
for needle in "Marine Trackline Geophysical" "Use liability: NOAA and NCEI cannot provide any warranty" \
              "Distribution liability: NOAA and NCEI make no warranty" "doi:10.7289/V5CZ35DR"; do
  grep -q -F "$needle" "$DOWNLOAD_DIR/iso_G00129.html" || {
    echo "rights check failed: ISO record lacks '$needle'" >&2; exit 1; }
done
if grep -q -i -E "non-?commercial|all rights reserved|proprietary" "$DOWNLOAD_DIR/iso_G00129.html"; then
  echo "rights check failed: ISO record mentions a restriction" >&2; exit 1
fi
echo "rights check ok: ISO G00129 carries liability/citation text only"

# Liveness: one-byte range GET on the first pinned cruise file.
first_url=$(awk -F'\t' 'NR==2{print $10}' "$SOURCES")
curl --fail --silent --show-error --location --range 0-0 --max-time 60 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness ok url=$first_url"

# Survey table (selection basis), pinned by SHA-256.
st="$DOWNLOAD_DIR/survey_tables.zip"
if [[ ! -f "$st" ]] || [[ "$(sha256sum "$st" | cut -d' ' -f1)" != "$SURVEY_SHA256" ]]; then
  rm -f "$st"
  "${CURL[@]}" -C - --output "$st.part" "$SURVEY_URL"
  [[ "$(stat -c %s "$st.part")" == "$SURVEY_SIZE" ]] || { echo "survey_tables.zip size mismatch" >&2; exit 1; }
  [[ "$(sha256sum "$st.part" | cut -d' ' -f1)" == "$SURVEY_SHA256" ]] || { echo "survey_tables.zip sha256 mismatch" >&2; exit 1; }
  mv "$st.part" "$st"
fi
python3 -I -c 'import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); assert "trk_survey.h77ts" in z.namelist(); assert z.read("trk_survey.h77ts").startswith(b"SURVEY_ID\tFORMAT_77\t")' "$st"
echo "survey table ok sha256=$SURVEY_SHA256"

valid_header() {  # MGD77T header row must name SURVEY_ID first and carry FREEAIR
  local line=""
  IFS= read -r line < "$1" || [[ -n "$line" ]] || return 1
  line="${line%$'\r'}"
  [[ "$line" == SURVEY_ID$'\t'* && $'\t'"$line"$'\t' == *$'\tFREEAIR\t'* ]]
}

drift=0; failed=0; done_n=0
while IFS=$'\t' read -r sid ship cdir fname size lm inst yr cg url; do
  [[ "$sid" == "survey_id" ]] && continue
  out="$M77T_DIR/$fname"
  if [[ -f "$out" ]]; then done_n=$((done_n + 1)); continue; fi
  ok=0
  for attempt in 1 2; do
    "${CURL[@]}" -C - --max-filesize 40000000 --output "$out.part" "$url" || { rm -f "$out.part"; continue; }
    got=$(stat -c %s "$out.part")
    if ! valid_header "$out.part"; then
      echo "invalid MGD77T header: $sid $url" >&2; rm -f "$out.part"; continue
    fi
    if [[ "$got" == "$size" ]]; then ok=1; break; fi
    if [[ "$attempt" == 2 ]]; then
      echo "DRIFT $sid pinned=$size got=$got (fresh refetch)"; drift=$((drift + 1)); ok=1; break
    fi
    echo "size mismatch $sid pinned=$size got=$got; refetching from scratch"
    rm -f "$out.part"
  done
  if [[ "$ok" == 1 ]]; then
    mv "$out.part" "$out"; done_n=$((done_n + 1))
    if (( done_n % 20 == 0 )); then echo "[$(date -Is)] files_done=$done_n"; fi
  else
    echo "FAILED $sid $url" >&2; failed=$((failed + 1))
  fi
  sleep 0.5
done < "$SOURCES"

echo "files_done=$done_n failed=$failed drift=$drift"
[[ "$failed" == 0 ]] || { echo "download incomplete: $failed files failed (re-run to resume)" >&2; exit 1; }
[[ "$drift" -le "$MAX_DRIFT" ]] || { echo "too many size drifts: $drift" >&2; exit 1; }

# Final ledger: every pinned file present with a valid header; record SHA-256.
{
  printf 'survey_id\tfile\tpinned_size\tsize\tsha256\n'
  while IFS=$'\t' read -r sid ship cdir fname size lm inst yr cg url; do
    [[ "$sid" == "survey_id" ]] && continue
    f="$M77T_DIR/$fname"
    [[ -f "$f" ]] || { echo "missing $f" >&2; exit 1; }
    valid_header "$f" || { echo "invalid header $f" >&2; exit 1; }
    printf '%s\t%s\t%s\t%s\t%s\n' "$sid" "$fname" "$size" "$(stat -c %s "$f")" "$(sha256sum "$f" | cut -d' ' -f1)"
  done < "$SOURCES"
} > "$DOWNLOAD_DIR/download_manifest.tsv.part"
mv "$DOWNLOAD_DIR/download_manifest.tsv.part" "$DOWNLOAD_DIR/download_manifest.tsv"
echo "total_bytes=$(du -sb "$M77T_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
