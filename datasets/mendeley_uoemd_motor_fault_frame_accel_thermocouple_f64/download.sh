#!/usr/bin/env bash
# Fetch the 128 MATLAB members of Mendeley Data record msxs4vj48g (version 2, CC BY 4.0,
# University of Ottawa Electric Motor Dataset UOEMD-VAFCVS):
#   - the dataset API JSON (DOI, version, licence, per-file size + publisher sha256),
#   - bytes 791,863,721..1,386,524,668 of the whole-dataset zip msxs4vj48g-2.zip
#     (1,386,524,669 B): the 128 '3_MatLab_Data_Files/*.mat' members are stored
#     contiguously at the end of the zip, followed only by the central directory and
#     EOCD, so one suffix range (594,660,948 B) holds exactly them plus the directory.
#     The 128 CSV copies (~790 MB compressed) and the time-axis CSV are never fetched.
# The per-file public-files URLs are Cloudflare-challenged, so the zip cache is the
# only anonymous path. public-api/zip answers 302 to a presigned S3 URL that expires
# after ~300 s, so every (resumed) attempt re-resolves the redirect and continues the
# .part file with an explicit byte range (206 + Content-Range + ETag checked).
# The suffix is then split: every member is inflated, checked (CRC-32, sizes, data
# descriptor, publisher sha256, MAT v5 header) and written as mat/<file>.mat; the
# suffix is deleted afterwards.
set -euo pipefail

DATASET_ID="mendeley_uoemd_motor_fault_frame_accel_thermocouple_f64"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

API_URL="https://data.mendeley.com/public-api/datasets/msxs4vj48g"
ZIP_URL="https://data.mendeley.com/public-api/zip/msxs4vj48g/download/2"
S3_PREFIX="https://prod-dcd-datasets-cache-zipfiles.s3.eu-west-1.amazonaws.com/msxs4vj48g-2.zip?"
ZIP_SIZE=1386524669
ZIP_ETAG='"4b3dd7cdb2609eec20dc1b75e4a7e2c8-7"'
FIRST=791863721
LAST=$((ZIP_SIZE - 1))
SUFFIX_SIZE=$((ZIP_SIZE - FIRST))
SUFFIX="$DL/msxs4vj48g-2.zip.bytes$FIRST-$LAST"
MAT_DIR="$DL/mat"
DONE="$MAT_DIR/.complete"
API_JSON="$DL/dataset_msxs4vj48g.json"
PY="$RECIPE_DIR/scripts/uoemd.py"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
UA="openzl-public-datasets-collection/1.0 ($DATASET_ID)"

# 1. dataset metadata (licence evidence, identity, per-file pins)
curl -fsS --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$API_JSON.part" "$API_URL"
mv "$API_JSON.part" "$API_JSON"
echo "metadata bytes=$(stat -c %s "$API_JSON")"
python3 -I -B "$PY" check-api "$API_JSON" "$MEMBERS"

resolve() {
  local url
  url="$(curl -fsS --retry 5 --retry-delay 5 --max-time 60 -A "$UA" -o /dev/null -w '%{redirect_url}' "$ZIP_URL")"
  case "$url" in
    "$S3_PREFIX"*) printf '%s' "$url" ;;
    *) echo "unexpected redirect target: ${url:0:120}" >&2; return 1 ;;
  esac
}

if [ ! -f "$DONE" ]; then
  # 2. byte suffix of the whole-dataset zip, resumable across expiring presigned URLs
  if [ ! -f "$SUFFIX" ]; then
    PART="$SUFFIX.part"; HDR="$SUFFIX.hdr"
    touch "$PART"
    attempt=0
    while :; do
      have=$(stat -c %s "$PART")
      [ "$have" -eq "$SUFFIX_SIZE" ] && break
      if [ "$have" -gt "$SUFFIX_SIZE" ]; then echo "overlong $PART ($have); restarting"; : > "$PART"; continue; fi
      attempt=$((attempt + 1))
      [ "$attempt" -le 80 ] || { echo "giving up after 80 attempts"; exit 1; }
      url="$(resolve)" || { sleep 15; continue; }
      start=$((FIRST + have))
      echo "[$(date -Is)] range $start-$LAST attempt=$attempt"
      rm -f "$HDR"
      curl -sS -A "$UA" --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        -r "$start-$LAST" -D "$HDR" -o - "$url" 2>>"$LOG_DIR/curl_stderr.log" >> "$PART" || true
      # last status line (a proxy may prepend "HTTP/1.1 200 Connection established")
      code="$(grep -E '^HTTP/' "$HDR" 2>/dev/null | tail -n 1 | awk '{print $2}' || true)"
      if [ "$code" != "206" ] \
         || ! grep -qi "^content-range: bytes $start-$LAST/$ZIP_SIZE" "$HDR" \
         || ! grep -qi "^etag: $ZIP_ETAG" "$HDR"; then
        echo "bad response http=$code $(grep -iE '^(content-range|etag):' "$HDR" 2>/dev/null | tr -d '\r' | tr '\n' ' '); truncating to $have"
        truncate -s "$have" "$PART"
        if grep -qi '^etag:' "$HDR" 2>/dev/null && ! grep -qi "^etag: $ZIP_ETAG" "$HDR"; then
          echo "upstream zip object changed (ETag); refusing to mix versions"; rm -f "$PART" "$HDR"; exit 1
        fi
        sleep 10
        continue
      fi
      echo "now $(stat -c %s "$PART")/$SUFFIX_SIZE bytes"
    done
    rm -f "$HDR"
    mv "$PART" "$SUFFIX"
  fi
  echo "suffix bytes=$(stat -c %s "$SUFFIX")"

  # 3. split + validate members (EOCD/central directory vs pins, local headers,
  #    inflate, data descriptors, CRC-32, publisher sha256, MAT v5 header)
  rc=0
  python3 -I -B "$PY" extract "$SUFFIX" "$FIRST" "$ZIP_SIZE" "$MEMBERS" "$MAT_DIR" || rc=$?
  if [ "$rc" -eq 3 ]; then
    echo "suffix failed validation; removing it so the next run refetches it"
    rm -f "$SUFFIX"; rm -rf "$MAT_DIR"
    exit 1
  elif [ "$rc" -ne 0 ]; then
    echo "extraction failed (rc=$rc)"; exit 1
  fi
  date -Is > "$DONE"
  rm -f "$SUFFIX"
fi
n=$(find "$MAT_DIR" -maxdepth 1 -name '*.mat' | wc -l)
[ "$n" -eq 128 ] || { echo "expected 128 MAT files in $MAT_DIR, found $n"; exit 1; }
echo "mat files=$n bytes=$(du -sb "$MAT_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
