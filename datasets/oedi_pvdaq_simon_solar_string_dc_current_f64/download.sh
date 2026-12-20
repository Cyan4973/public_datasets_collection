#!/usr/bin/env bash
# Fetch the pinned PVDAQ 2023 Solar Data Prize system 9069 (Simon Solar Farm)
# resources from the public, anonymous OEDI S3 data lake:
#   - 9069_system_metadata.json (channel table, units, plant description)
#   - the 'DC CURRENT STRING 01 (A)' CSV of every other combiner box in sorted
#     combiner order (104 of 207), exactly as listed in sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="oedi_pvdaq_simon_solar_string_dc_current_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-oedi-pvdaq-download/1.0"
EXPECTED_FILES=105
EXPECTED_BYTES=552241618

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first CSV.
first_url="$(awk -F'\t' '$1=="string01_csv"{print $7; exit}' "$RECIPE_DIR/sources.tsv")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness ok url=$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'kind\tcombiner\tfilename\tsize_bytes\tmd5_etag\tsha256\turl\n' > "$plan.tmp"

count=0
total=0
while IFS=$'\t' read -r kind combiner key filename size_bytes etag url; do
  [[ "$kind" != "kind" ]] || continue
  [[ "$url" == https://oedi-data-lake.s3.amazonaws.com/* ]] || { echo "bad sources row: $kind $filename" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit kind=$kind bytes=$size_bytes file=$filename"
  else
    echo "fetch kind=$kind bytes=$size_bytes file=$filename"
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize 20000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    mv "$target.part" "$target"
  fi
  if ! actual_sha="$(python3 -I "$RECIPE_DIR/scripts/hashcheck.py" "$target" "$size_bytes" "$etag")"; then
    rm -f "$target"
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$combiner" "$filename" "$size_bytes" \
    "$etag" "$actual_sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/semantic_check.py" "$DOWNLOAD_DIR" "$RECIPE_DIR/sources.tsv"

mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
