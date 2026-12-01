#!/usr/bin/env bash
# Fetch the IMOS Animal Tracking Facility static QC release (2007-2017,
# doi:10.4225/69/5979810a7dd6f) resources this recipe needs, anonymously from
# the public imos-data S3 bucket:
#   1. AA_README.txt   (pinned size/MD5; DOI line checked)
#   2. TagMetadata.txt (pinned size/MD5/SHA-256; header checked; the
#      PRESSURE-0.3032/0.303 and TEMPERATURE-0.1569 selection re-derived and
#      required to equal scripts/files.tsv)
#   3. the GeoNetwork ISO record of the DOI (CC BY 4.0 + IMOS acknowledgement
#      text checked; not byte-pinned, it is rendered on request)
#   4. the 316 per-tag detection CSVs listed in scripts/files.tsv
#      (511,024,950 bytes), one resumable .part per file, size and S3 ETag MD5
#      checked (size only for the 3 multipart-ETag objects), then every file's
#      header / field count / transmitter IDs checked.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="imos_atf_acoustic_tag_pressure_adc_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I "$RECIPE_DIR/scripts/imos_atf.py")
FILES_TSV="$RECIPE_DIR/scripts/files.tsv"
UA="openzl-public-datasets-imos-atf/1.0"

BASE="https://imos-data.s3-ap-southeast-2.amazonaws.com/IMOS/AATAMS/acoustic_tagging"
GN_URL="https://catalogue-imos.aodn.org.au/geonetwork/srv/api/records/0ede6b3d-8635-472f-b91c-56a758b4e091/formatters/xml"
README_SIZE=641
README_MD5="8a021b1ce10c192beb3bcb7df2c1b967"
META_SIZE=974366
META_MD5="f3306f9a8048f4a9f71e5600b24d7e5b"
META_SHA256="a3422d490b6e57d9ebf0f1db54ce21dbdf772acfdc868536f7fe6008c1fa3308"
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

# 2. TagMetadata (sensor type / slope per transmitter) + selection check
small_get "$BASE/TagMetadata.txt" "$DOWNLOAD_DIR/TagMetadata.txt" 2000000
check_file "$DOWNLOAD_DIR/TagMetadata.txt" "$META_SIZE" "$META_MD5" "$META_SHA256"
"${PY[@]}" check-meta "$DOWNLOAD_DIR/TagMetadata.txt" "$FILES_TSV"

# 3. license record of the DOI
small_get "$GN_URL" "$DOWNLOAD_DIR/geonetwork_0ede6b3d.xml" 5000000
"${PY[@]}" check-license "$DOWNLOAD_DIR/geonetwork_0ede6b3d.xml"

# 4. detection CSVs
n=0
total=0
while IFS=$'\t' read -r name size etag; do
  case "$name" in ''|'#'*) continue ;; esac
  n=$((n + 1))
  fetch_resumable "$BASE/$name" "$DOWNLOAD_DIR/csv/$name" "$size" "$etag"
  total=$((total + size))
  if [ $((n % 25)) -eq 0 ]; then echo "[$(date -Is)] $n files ok ($total bytes)"; fi
done < "$FILES_TSV"
echo "csv files ok: $n files, $total bytes"
if [ "$n" -ne 316 ] || [ "$total" -ne 511024950 ]; then
  echo "FATAL: expected 316 files / 511024950 bytes" >&2
  exit 1
fi
"${PY[@]}" check-csvs "$DOWNLOAD_DIR/TagMetadata.txt" "$FILES_TSV" "$DOWNLOAD_DIR/csv"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
