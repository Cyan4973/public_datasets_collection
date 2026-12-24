#!/usr/bin/env bash
# Fetch the IMOS Animal Tracking Facility static QC release (2007-2017,
# doi:10.4225/69/5979810a7dd6f) resources this recipe needs, anonymously:
#   1. AA_README.txt   (pinned size/MD5; static-release DOI line checked)
#   2. TagMetadata.txt (pinned size/MD5/SHA-256; header checked; every row of
#      scripts/pinger_files.tsv re-derived as a PINGER-only tag; disjointness
#      from the accepted u8 recipe's files checked)
#   3. the license record of the DOI: the AODN GeoNetwork ISO XML, or, when the
#      catalogue serves its maintenance page, the same record (same UUID) from
#      the AODN portal OGC API. CC BY 4.0 + IMOS acknowledgement + DOI must be
#      present in one of them; otherwise the run FAILS (retry later).
#   4. the 620 picked per-tag detection CSVs (2,278,627,425 bytes; every 2nd
#      PINGER-only CSV of >= 130,000 bytes in sorted name order), resumable
#      curl -C - per file, size and S3 ETag MD5 checked (size only for the 38
#      multipart-ETag objects), then header / field count / timestamp format.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imos_atf_pinger_tag_detection_timestamp_s_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/imos_pinger.py")
UA="openzl-public-datasets-imos-atf/1.0"

BASE="https://imos-data.s3-ap-southeast-2.amazonaws.com/IMOS/AATAMS/acoustic_tagging"
UUID="0ede6b3d-8635-472f-b91c-56a758b4e091"
GN_URL="https://catalogue-imos.aodn.org.au/geonetwork/srv/api/records/$UUID/formatters/xml"
OGC_URL="https://portal.aodn.org.au/api/v1/ogc/collections/$UUID"
README_SIZE=641
README_MD5="8a021b1ce10c192beb3bcb7df2c1b967"
META_SIZE=974366
META_MD5="f3306f9a8048f4a9f71e5600b24d7e5b"
META_SHA256="a3422d490b6e57d9ebf0f1db54ce21dbdf772acfdc868536f7fe6008c1fa3308"
EXPECT_FILES=620
EXPECT_BYTES=2278627425
MAX_ATTEMPTS=12

mkdir -p "$DOWNLOAD_DIR/csv" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get <url> <out> <max_bytes>
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 60 --max-time 300 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1" < /dev/null
  mv "$2.part" "$2"
}

check_file() {  # check_file <file> <size> <etag> [sha256]
  local f="$1" size md5
  size="$(stat -c %s "$f")"
  if [ "$size" -ne "$2" ]; then echo "size mismatch: $f $size != $2" >&2; return 1; fi
  if [[ "$3" =~ ^[0-9a-f]{32}$ ]]; then
    md5="$(md5sum "$f" | cut -d' ' -f1)"
    if [ "$md5" != "$3" ]; then echo "md5 mismatch: $f $md5 != $3" >&2; return 1; fi
  fi
  if [ -n "${4:-}" ]; then
    local sha
    sha="$(sha256sum "$f" | cut -d' ' -f1)"
    if [ "$sha" != "$4" ]; then echo "sha256 mismatch: $f $sha != $4" >&2; return 1; fi
  fi
  return 0
}

fetch_resumable() {  # fetch_resumable <url> <out> <size> <etag>
  local url="$1" out="$2" size="$3" etag="$4" attempt=0 have
  if [ -f "$out" ] && check_file "$out" "$size" "$etag"; then return 0; fi
  rm -f "$out"
  while :; do
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -eq "$size" ]; then break; fi
    if [ "$have" -gt "$size" ]; then echo "oversized partial $out.part; restarting"; rm -f "$out.part"; continue; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $(basename "$out") incomplete after $MAX_ATTEMPTS attempts ($have of $size bytes)" >&2
      return 1
    fi
    if ! curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size + 4096)) --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null; then
      echo "curl interrupted for $(basename "$out") at attempt $attempt; resuming"
      sleep $((attempt < 6 ? 5 * attempt : 30))
    fi
  done
  if ! check_file "$out.part" "$size" "$etag"; then
    rm -f "$out.part"
    echo "FATAL: $(basename "$out") failed the pinned size/MD5 check" >&2
    return 1
  fi
  mv "$out.part" "$out"
}

# 1. README (static-release DOI statement)
small_get "$BASE/AA_README.txt" "$DOWNLOAD_DIR/AA_README.txt" 100000
check_file "$DOWNLOAD_DIR/AA_README.txt" "$README_SIZE" "$README_MD5"
"${PY[@]}" check-readme "$DOWNLOAD_DIR/AA_README.txt"

# 2. TagMetadata (sensor type per transmitter) + PINGER-only selection check
small_get "$BASE/TagMetadata.txt" "$DOWNLOAD_DIR/TagMetadata.txt" 2000000
check_file "$DOWNLOAD_DIR/TagMetadata.txt" "$META_SIZE" "$META_MD5" "$META_SHA256"
"${PY[@]}" check-meta "$DOWNLOAD_DIR/TagMetadata.txt"

# 3. license record of the DOI (GeoNetwork XML, else the AODN portal OGC-API JSON of the same UUID)
license_ok=0
if small_get "$GN_URL" "$DOWNLOAD_DIR/geonetwork_$UUID.xml" 5000000 \
    && "${PY[@]}" check-license "$DOWNLOAD_DIR/geonetwork_$UUID.xml"; then
  license_ok=1
else
  echo "GeoNetwork record unusable (maintenance page or error); trying the AODN portal OGC-API record"
  if small_get "$OGC_URL" "$DOWNLOAD_DIR/aodn_ogc_$UUID.json" 5000000 \
      && "${PY[@]}" check-license "$DOWNLOAD_DIR/aodn_ogc_$UUID.json"; then
    license_ok=1
  fi
fi
if [ "$license_ok" -ne 1 ]; then
  echo "FATAL: no license record could be verified (both AODN catalogues unavailable?); retry later" >&2
  exit 1
fi

# 4. detection CSVs (the picks derived from scripts/pinger_files.tsv)
n=0
total=0
while IFS=$'\t' read -r name size etag; do
  n=$((n + 1))
  fetch_resumable "$BASE/$name" "$DOWNLOAD_DIR/csv/$name" "$size" "$etag"
  total=$((total + size))
  if [ $((n % 50)) -eq 0 ]; then echo "[$(date -Is)] $n files ok ($total bytes)"; fi
done < <("${PY[@]}" picks)
echo "csv files ok: $n files, $total bytes"
if [ "$n" -ne "$EXPECT_FILES" ] || [ "$total" -ne "$EXPECT_BYTES" ]; then
  echo "FATAL: expected $EXPECT_FILES files / $EXPECT_BYTES bytes" >&2
  exit 1
fi
"${PY[@]}" check-csvs "$DOWNLOAD_DIR/TagMetadata.txt" "$DOWNLOAD_DIR/csv"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
