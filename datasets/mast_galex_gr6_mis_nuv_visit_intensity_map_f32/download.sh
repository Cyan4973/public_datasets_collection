#!/usr/bin/env bash
# Fetch the 16 GALEX GR6 MIS NUV single-visit intensity maps (<tile>_0001-nd-int.fits.gz)
# pinned in sources.tsv from the anonymous MAST stpubdata S3 bucket, plus the MAST
# data-use page as rights evidence. Each object is pinned by key, size and ETag
# (If-Match), resumable with curl -C -, and semantically validated (full gunzip with
# CRC, FITS header regime, header SHA-256 from discovery) before it is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mast_galex_gr6_mis_nuv_visit_intensity_map_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
GZ_DIR="$DOWNLOAD_DIR/nd_int"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
EXPECTED_FILES=16
EXPECTED_BYTES=255582680
LICENSE_URL="https://archive.stsci.edu/publishing/data-use"
UA="openzl-public-datasets-galex-gr6/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$GZ_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Rights evidence: transport failure only warns; a fetched page without the CC0 sentence is fatal.
ev="$DOWNLOAD_DIR/evidence/mast_data_use.html"
if curl --fail --silent --show-error --location --retry 3 --retry-delay 3 --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$ev.part" "$LICENSE_URL"; then
  mv "$ev.part" "$ev"
  python3 "$CHECK" evidence "$ev"
else
  rm -f "$ev.part"
  echo "WARNING evidence_unavailable url=$LICENSE_URL (transport failure); rights rest on the README citation"
fi

# Liveness: one-byte range GET on the first pinned object.
first_url="$(awk -F'\t' 'NR==2 {print $3}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'name\tobject_size\tetag\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r name url etag size; do
  target="$GZ_DIR/$name"
  sha=""
  if [[ -s "$target" ]]; then
    if ! sha="$(python3 "$CHECK" gz "$target" "$SOURCES" "$name" </dev/null)"; then
      echo "stale_or_invalid_cache file=$name; refetching"
      rm -f "$target"
    else
      echo "cached file=$name sha256=$sha"
    fi
  fi
  if [[ ! -s "$target" ]]; then
    part="$target.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    attempt=0
    while [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size )); do
      attempt=$((attempt + 1))
      if (( attempt > 8 )); then
        echo "FATAL could not complete file=$name after $((attempt - 1)) passes" >&2
        exit 1
      fi
      # If-Match pins the object version: a replaced object answers 412 instead of mixed bytes.
      if ! curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --header "If-Match: \"$etag\"" \
        --user-agent "$UA" --output "$part" "$url" </dev/null; then
        echo "WARNING partial transfer file=$name pass=$attempt; resuming"
      fi
      [[ -f "$part" ]] || : > "$part"
      if (( $(stat -c %s "$part") > size )); then
        echo "FATAL file=$name grew beyond pinned size $size" >&2
        rm -f "$part"
        exit 1
      fi
    done
    if ! sha="$(python3 "$CHECK" gz "$part" "$SOURCES" "$name" </dev/null)"; then
      echo "FATAL semantic validation failed file=$name" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$name bytes=$size sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\n' "$name" "$size" "$etag" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $3 "|" $4 "|" $5}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
