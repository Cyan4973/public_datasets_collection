#!/usr/bin/env bash
# Fetch the pinned NREL MOIS hourly LoadCell TDMS files listed in sources.tsv
# from the public DOE Marine Energy Data Lake bucket (anonymous S3 HTTPS).
# Each file is resumable (curl -C - into .part), then checked for its exact
# size, its pinned S3 ETag (single-part upload, so ETag = MD5 of the content),
# and the exact two-segment TDMS layout with 180,000 interleaved f64 rows
# before it is accepted. SHA-256 is recorded in download_manifest.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nrel_mois_azura_wec_mooring_load_cell_lc2_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SOURCE_DIR="$DOWNLOAD_DIR/tdms"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://marine-energy-data.s3.amazonaws.com"
UA="openzl-public-datasets-mois-loadcell-download/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$SOURCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

EXPECTED_FILES="$(awk -F'\t' 'NR > 1 && NF' "$RECIPE_DIR/sources.tsv" | wc -l)"
EXPECTED_BYTES="$(awk -F'\t' 'NR > 1 && NF {s += $4} END {printf "%d", s}' "$RECIPE_DIR/sources.tsv")"
echo "pinned files=$EXPECTED_FILES bytes=$EXPECTED_BYTES"

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR == 2 {print $3}' "$RECIPE_DIR/sources.tsv")"
curl -fsSL --max-time 60 --retry 3 -r 0-0 -o /dev/null -A "$UA" "$BASE_URL/$first_key"

MANIFEST_TMP="$DOWNLOAD_DIR/download_manifest.tsv.tmp"
printf 'key\tfilename\tsize_bytes\tetag\tsha256\turl\n' > "$MANIFEST_TMP"

count=0
total=0
while IFS=$'\t' read -r day target_hour key size_bytes etag last_modified; do
  [[ "$day" != "day" && -n "$day" ]] || continue
  filename="${key##*/}"
  url="$BASE_URL/$key"
  target="$SOURCE_DIR/$filename"
  part="$target.part"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit $filename"
    mv "$target" "$part"
  else
    rm -f "$target"
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > size_bytes )); then
      echo "discarding oversized partial $filename ($have bytes)"
      rm -f "$part"
      have=0
    fi
    if (( have < size_bytes )); then
      echo "fetch $filename (resume from $have of $size_bytes bytes)"
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        -sS -A "$UA" -o "$part" "$url" < /dev/null
    fi
  fi
  actual="$(stat -c %s "$part")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "size mismatch $filename expected=$size_bytes actual=$actual; removing partial" >&2
    rm -f "$part"
    exit 1
  fi
  if ! sha256="$(python3 "$RECIPE_DIR/scripts/mois_lc2.py" check-download "$part" "$key" "$size_bytes" "$etag" < /dev/null)"; then
    echo "semantic validation failed for $filename; removing it so a re-run refetches" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$key" "$filename" "$size_bytes" "$etag" "$sha256" "$url" >> "$MANIFEST_TMP"
  count=$((count + 1))
  total=$((total + size_bytes))
  echo "ok $filename sha256=$sha256 ($count/$EXPECTED_FILES)"
done < "$RECIPE_DIR/sources.tsv"

if [[ "$count" != "$EXPECTED_FILES" || "$total" != "$EXPECTED_BYTES" ]]; then
  echo "unexpected totals files=$count bytes=$total (want $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
mv "$MANIFEST_TMP" "$DOWNLOAD_DIR/download_manifest.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
