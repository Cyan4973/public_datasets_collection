#!/usr/bin/env bash
# Fetch the 333 pinned NOKIA daily members of calendar year 2014 from
# RawCMLdata.zip (4TU.ResearchData, CC BY 4.0) by HTTP byte ranges, plus the
# item metadata (license evidence), the zip64 central directory and the
# authors' R conversion script. Each member range is validated (local header,
# method, size, CRC-32 against the central directory, gzip magic, CSV header)
# and stored as its inner .csv.gz file. Re-runs skip validated members.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tudelft_4tu_nl_cml_nokia_received_power_i8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
MEMBERS_DIR="$DL/RawCMLdata_2014_NOKIA"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL" "$MEMBERS_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

ARTICLE_URL="https://data.4tu.nl/v2/articles/be252844-b672-471e-8d69-27269a862ec1"
ZIP_URL="https://data.4tu.nl/file/be252844-b672-471e-8d69-27269a862ec1/ef14e92c-5847-4958-b535-215c21ca72b8"
RSCRIPT_URL="https://data.4tu.nl/file/be252844-b672-471e-8d69-27269a862ec1/e123e9ce-5b05-4570-aefa-b3144fb9efc2"
ZIP_SIZE=12570246522
CD_OFFSET=12569907710
HELPER="$RECIPE_DIR/scripts/zipmember.py"
UA="openzl-public-datasets/1.0"
CURL_COMMON=(--globoff --fail --silent --show-error --location --retry 10 --retry-all-errors
  --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# 1. Item metadata (license, DOI, pinned archive size/MD5) and the R script.
curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize 5000000 \
  --output "$DL/article.json.part" "$ARTICLE_URL"
mv "$DL/article.json.part" "$DL/article.json"
if [[ ! -f "$DL/RawCML_to_RAINLINKFormat.R" ]]; then
  curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize 1000000 \
    --output "$DL/RawCML_to_RAINLINKFormat.R.part" "$RSCRIPT_URL"
  mv "$DL/RawCML_to_RAINLINKFormat.R.part" "$DL/RawCML_to_RAINLINKFormat.R"
fi
python3 -I "$HELPER" metadata "$DL/article.json" "$DL/RawCML_to_RAINLINKFormat.R"

# 2. Liveness and size of the archive (one-byte range GET).
probe_hdr="$(curl "${CURL_COMMON[@]}" --max-time 120 --range 0-0 --dump-header - --output /dev/null "$ZIP_URL")"
total="$(printf '%s\n' "$probe_hdr" | tr -d '\r' | awk -F'/' 'tolower($0) ~ /^content-range:/ {print $NF}' | tail -1)"
if [[ "$total" != "$ZIP_SIZE" ]]; then
  echo "FATAL: archive size via Content-Range is '$total', expected $ZIP_SIZE" >&2
  exit 1
fi

# 3. zip64 central directory (+ EOCD records) by range; pinned by sha256 in the helper.
if [[ ! -f "$DL/central_directory.bin" ]]; then
  curl "${CURL_COMMON[@]}" --max-time 600 --range "$CD_OFFSET-$((ZIP_SIZE - 1))" \
    --output "$DL/central_directory.bin.part" "$ZIP_URL"
  mv "$DL/central_directory.bin.part" "$DL/central_directory.bin"
fi
python3 -I "$HELPER" plan "$DL/central_directory.bin" "$RECIPE_DIR/members_2014.tsv" "$DL/fetch_plan.tsv"

# 4. Member ranges.
n=0; fetched=0; reused=0
while IFS=$'\t' read -r base name method csize usize crc start end; do
  n=$((n + 1))
  out="$MEMBERS_DIR/$base"
  if [[ -f "$out" ]] && [[ "$(stat -c %s "$out")" == "$usize" ]]; then
    reused=$((reused + 1))
    continue
  fi
  part="$MEMBERS_DIR/$base.zipentry.part"
  rm -f "$part"
  ok=0
  for attempt in 1 2 3 4 5; do
    if curl "${CURL_COMMON[@]}" --range "$start-$end" --output "$part" "$ZIP_URL" < /dev/null && \
       [[ "$(stat -c %s "$part")" == "$((end - start + 1))" ]]; then
      ok=1; break
    fi
    echo "warn: member $base attempt $attempt failed or short; retrying" >&2
    rm -f "$part"; sleep 10
  done
  if [[ "$ok" != 1 ]]; then
    echo "FATAL: could not fetch member $base" >&2
    exit 1
  fi
  python3 -I "$HELPER" extract "$part" "$name" "$method" "$csize" "$usize" "$crc" "$out" < /dev/null
  rm -f "$part"
  fetched=$((fetched + 1))
  if (( fetched % 25 == 0 )); then echo "[$(date -Is)] progress members=$n fetched=$fetched reused=$reused"; fi
done < "$DL/fetch_plan.tsv"
echo "members total=$n fetched=$fetched reused=$reused"

# 5. Re-check every stored member (size + CRC-32) and write the inventory.
python3 -I "$HELPER" check "$RECIPE_DIR/members_2014.tsv" "$MEMBERS_DIR"
du -sb "$DL"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
