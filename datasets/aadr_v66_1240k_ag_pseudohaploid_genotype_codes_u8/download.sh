#!/usr/bin/env bash
# AADR v66.p1 (Harvard Dataverse doi:10.7910/DVN/FFIDCW, version 14.0, CC0-1.0):
# fetch the pinned metadata (.ind, .anno, md5sum list, version JSON), the 48-byte TGENO
# header and exactly 400 individual records (308,254 bytes each, 123,301,600 bytes) of
# v66.p1_1240K.aadr.patch.PUB.geno (7.1 GB) by HTTP byte ranges. Nothing else of the
# .geno is requested. Every range request goes through the Dataverse access API URL
# (which redirects to a short-lived presigned S3 URL); redirects are never cached.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aadr_v66_1240k_ag_pseudohaploid_genotype_codes_u8"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://dataverse.harvard.edu/api"
GENO_URL="$API/access/datafile/13994829"
UA="openzl-public-datasets-aadr-download/1.0"
PY="python3 -I $RECIPE_DIR/scripts/aadr_tgeno.py"

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/records" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

CURL_COMMON=(--fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

# fetch_small <url> <dest> <bytes> <md5>: whole small file pinned by size and md5.
fetch_small() {
  local url="$1" dest="$2" bytes="$3" md5="$4" attempt
  if [[ -f "$dest" ]] && [[ "$(stat -c %s "$dest")" == "$bytes" ]] \
    && [[ "$(md5sum "$dest" | awk '{print $1}')" == "$md5" ]]; then
    return 0
  fi
  for attempt in 1 2 3; do
    rm -f "$dest.part"
    curl "${CURL_COMMON[@]}" --output "$dest.part" "$url" || true
    if [[ -f "$dest.part" ]] && [[ "$(stat -c %s "$dest.part")" == "$bytes" ]] \
      && [[ "$(md5sum "$dest.part" | awk '{print $1}')" == "$md5" ]]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "size/md5 mismatch for $url (attempt $attempt)" >&2
    sleep $((attempt * 10))
  done
  echo "pinned resource changed or unreachable: $url" >&2
  exit 1
}

# fetch_range <start> <end> <dest>: inclusive byte range of the .geno via the API URL.
# The final response must be HTTP 206 with exactly end-start+1 bytes. --max-filesize
# refuses a server that ignores Range and starts sending the 7.1 GB file (floor 1 MiB so
# the small redirect hop never trips it).
fetch_range() {
  local start="$1" end="$2" dest="$3" want=$(( $2 - $1 + 1 )) code attempt cap
  cap=$(( want + 1 > 1048576 ? want + 1 : 1048576 ))
  for attempt in $(seq 1 8); do
    rm -f "$dest.part"
    code=$(curl "${CURL_COMMON[@]}" --max-filesize "$cap" --range "$start-$end" \
      --write-out '%{http_code}' --output "$dest.part" "$GENO_URL" < /dev/null) || true
    if [[ "$code" == "206" ]] && [[ -f "$dest.part" ]] && [[ "$(stat -c %s "$dest.part")" == "$want" ]]; then
      mv "$dest.part" "$dest"
      return 0
    fi
    echo "range $start-$end: HTTP '$code', $(stat -c %s "$dest.part" 2>/dev/null || echo 0) bytes (attempt $attempt)" >&2
    rm -f "$dest.part"
    sleep $((attempt * 15))
  done
  echo "could not fetch range $start-$end of $GENO_URL" >&2
  exit 1
}

# 1. Pinned metadata and license evidence.
version_json="$DOWNLOAD_DIR/meta/dataset_version_14.0.json"
if [[ ! -s "$version_json" ]]; then
  curl "${CURL_COMMON[@]}" --max-time 300 --output "$version_json.part" \
    "$API/datasets/:persistentId/versions/14.0?persistentId=doi:10.7910/DVN/FFIDCW"
  mv "$version_json.part" "$version_json"
fi
fetch_small "$API/access/datafile/13995422" "$DOWNLOAD_DIR/meta/v66.p1__files.md5sum" 1769 \
  ef9e9d78750808e28d33b4074098c5e8
fetch_small "$API/access/datafile/13994513" "$DOWNLOAD_DIR/meta/v66.p1_1240K.aadr.patch.PUB.ind" 1017460 \
  19a434ac954bcd10dbb8dba1d1188a09
fetch_small "$API/access/datafile/13994515" "$DOWNLOAD_DIR/meta/v66.p1_1240K.aadr.PUB.anno" 13443726 \
  a2db1ac16f0f3558ed66fb251e1d5c7d
# Version 14.0 released, CC0-1.0, no termsOfUse, datafile ids/sizes/md5 as pinned,
# md5sum list agrees, .ind/.anno row order identical, EIGENSOFT .ind hash = 5b63c3d2.
$PY metadata --download-dir "$DOWNLOAD_DIR"

# 2. TGENO header (48 bytes): magic, nind 23089, nsnp 1233013, .ind hash, geometry.
if [[ ! -f "$DOWNLOAD_DIR/header.bin" ]]; then
  fetch_range 0 47 "$DOWNLOAD_DIR/header.bin"
fi
$PY header --file "$DOWNLOAD_DIR/header.bin" || { rm -f "$DOWNLOAD_DIR/header.bin"; exit 1; }

# 3. Deterministic selection of 400 individuals (see manifest filtering).
$PY plan --download-dir "$DOWNLOAD_DIR" > "$DOWNLOAD_DIR/plan.tsv.tmp"
mv "$DOWNLOAD_DIR/plan.tsv.tmp" "$DOWNLOAD_DIR/plan.tsv"

# 4. One range GET per selected individual, throttled; each record is checked
#    (length, zero padding, codes in {0,2,3}, missingness policy, anno consistency).
n=0
fetched=0
while IFS=$'\t' read -r seq ind_row gid master sex group hits start end; do
  dest="$DOWNLOAD_DIR/records/$(printf '%05d' "$ind_row").tgeno"
  if [[ -f "$dest" ]] && $PY check --file "$dest" --hits "$hits" < /dev/null > /dev/null 2>&1; then
    n=$((n + 1))
    continue
  fi
  fetch_range "$start" "$end" "$dest"
  if ! $PY check --file "$dest" --hits "$hits" < /dev/null; then
    echo "semantic check failed for $gid (row $ind_row); removing it" >&2
    rm -f "$dest"
    exit 1
  fi
  n=$((n + 1))
  fetched=$((fetched + 1))
  sleep 0.5
done < "$DOWNLOAD_DIR/plan.tsv"
if [[ "$n" != "400" ]]; then echo "expected 400 records, have $n" >&2; exit 1; fi
echo "records present=$n fetched_this_run=$fetched"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
