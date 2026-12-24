#!/usr/bin/env bash
# Fetch the 24 pinned MRO CTX EDR images listed in sources.tsv (one per evenly
# spaced mrox volume, 2007-2026) plus the volume AAREADME (rights/provenance
# evidence) from the NASA PDS Imaging Node, anonymously over HTTPS.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_pds_mro_ctx_edr_sqroot_companded_dn_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
EDR_DIR="$DOWNLOAD_DIR/edr"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BASE="https://planetarydata.jpl.nasa.gov/img/data/mro/ctx"
UA="openzl-public-datasets-mro-ctx/1.0"
EXPECTED_FILES=24
EXPECTED_BYTES=869915136
AAREADME_URL="$BASE/mrox_5509/aareadme.txt"
AAREADME_SIZE=9099
AAREADME_MD5=5714fcb59d9e18126bd5d5cd67255d0c

mkdir -p "$EDR_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned image.
first_url="$(awk -F'\t' 'NR==2 {print $3}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$first_url"
echo "liveness_ok url=$first_url"

# Rights/provenance evidence: volume AAREADME, pinned by size and MD5.
ev="$DOWNLOAD_DIR/evidence/aareadme.txt"
if [[ ! -s "$ev" || "$(stat -c %s "$ev")" != "$AAREADME_SIZE" || "$(md5sum "$ev" | cut -d' ' -f1)" != "$AAREADME_MD5" ]]; then
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize 1000000 \
    --user-agent "$UA" --output "$ev.part" "$AAREADME_URL"
  if [[ "$(stat -c %s "$ev.part")" != "$AAREADME_SIZE" || "$(md5sum "$ev.part" | cut -d' ' -f1)" != "$AAREADME_MD5" ]]; then
    echo "FATAL AAREADME size/MD5 changed ($AAREADME_URL); review rights evidence" >&2
    rm -f "$ev.part"
    exit 1
  fi
  mv "$ev.part" "$ev"
fi
python3 "$CHECK" evidence "$ev"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'volume\tproduct_id\tsize_bytes\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r volume product url size; do
  mkdir -p "$EDR_DIR/$volume"
  img="$EDR_DIR/$volume/$product.IMG"
  sha=""
  if [[ -s "$img" ]]; then
    if ! sha="$(python3 "$CHECK" file "$img" "$SOURCES" "$product")"; then
      echo "stale_or_invalid_cache product=$product; refetching"
      rm -f "$img"
      sha=""
    fi
  fi
  if [[ ! -s "$img" ]]; then
    if [[ -s "$img.part" ]] && (( $(stat -c %s "$img.part") > size )); then
      rm -f "$img.part"
    fi
    curl --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 60000000 \
      --user-agent "$UA" --output "$img.part" "$url"
    actual="$(stat -c %s "$img.part")"
    if [[ "$actual" != "$size" ]]; then
      echo "FATAL size mismatch product=$product expected=$size actual=$actual" >&2
      rm -f "$img.part"
      exit 1
    fi
    if ! sha="$(python3 "$CHECK" file "$img.part" "$SOURCES" "$product")"; then
      echo "FATAL semantic validation failed product=$product" >&2
      rm -f "$img.part"
      exit 1
    fi
    mv "$img.part" "$img"
    fetched=$((fetched + 1))
    echo "fetched product=$product volume=$volume sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\n' "$volume" "$product" "$size" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $3 "|" $4}' "$SOURCES")
mv "$plan.part" "$plan"

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
