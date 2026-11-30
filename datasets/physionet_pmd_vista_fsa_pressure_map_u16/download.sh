#!/usr/bin/env bash
# Fetch PhysioNet "A Pressure Map Dataset for In-bed Posture Classification"
# (pmd) 1.0.0, Experiment I only: the release SHA256SUMS.txt plus the 221
# posture files experiment-i/S1..S13/1..17.txt (103,920,840 B), from the
# anonymous PhysioNet open-data S3 mirror. Every file is checked against the
# pinned size and SHA-256 (scripts/pmd_files.tsv), which must also be vouched
# for by the pinned release SHA256SUMS.txt, and then structurally decoded
# (2048 unsigned integers per line, 20-400 frames per file).
# Experiment II (different mat, averaged frames), experiment-info.docx and the
# subject-info CSV (demographics) are deliberately not downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="physionet_pmd_vista_fsa_pressure_map_u16"
VERSION="1.0.0"
BASE_URL="${PMD_BASE_URL:-https://physionet-open.s3.amazonaws.com/pmd/$VERSION}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-physionet-pmd/1.0"
MAX_ATTEMPTS="${PMD_MAX_ATTEMPTS:-4}"
SUMS_SHA256="ef1511cd7dfde50b2c2438022ab486c264ad93e93263a63852a3a9884d086262"
SUMS_SIZE=71309

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID version=$VERSION base=$BASE_URL"

sha_ok() {
  printf '%s  %s\n' "$1" "$2" | sha256sum --check --status
}

# Liveness: one-byte range GET on the checksum list.
code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
  --output /dev/null --write-out '%{http_code}' "$BASE_URL/SHA256SUMS.txt" || true)"
echo "liveness url=$BASE_URL/SHA256SUMS.txt http=$code"
case "$code" in 200|206) ;; *) echo "FATAL: liveness check failed (http=$code)" >&2; exit 1 ;; esac

fetch_file() {
  # fetch_file <relpath> <size> <sha256>
  local rel="$1" size="$2" sha="$3"
  local out="$DOWNLOAD_DIR/$rel" part="$DOWNLOAD_DIR/$rel.part"
  mkdir -p "$(dirname "$out")"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && sha_ok "$sha" "$out"; then
    echo "cache_hit file=$rel bytes=$size"
    return 0
  fi
  rm -f "$out"
  local attempt=0 have rc
  while :; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then
      echo "FATAL: $rel not obtained after $MAX_ATTEMPTS attempts" >&2
      exit 1
    fi
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then
      echo "discard oversized partial file=$rel have=$have expected=$size"
      rm -f "$part"; have=0
    fi
    if [ "$have" -lt "$size" ]; then
      rc=0
      curl --fail --silent --show-error --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 1))" \
        --user-agent "$UA" --output "$part" "$BASE_URL/$rel" || rc=$?
      if [ "$rc" != "0" ]; then
        echo "curl_exit=$rc file=$rel attempt=$attempt (will resume)"
        sleep 5
        continue
      fi
    fi
    have="$(stat -c %s "$part")"
    if [ "$have" != "$size" ]; then
      echo "size_mismatch file=$rel have=$have expected=$size (will resume)"
      continue
    fi
    if ! sha_ok "$sha" "$part"; then
      echo "sha256_mismatch file=$rel attempt=$attempt; discarding partial file"
      rm -f "$part"
      continue
    fi
    mv "$part" "$out"
    echo "fetched file=$rel bytes=$size"
    return 0
  done
}

fetch_file "SHA256SUMS.txt" "$SUMS_SIZE" "$SUMS_SHA256"
SUMS="$DOWNLOAD_DIR/SHA256SUMS.txt"

mapfile -t RESOURCES < <(python3 -I "$RECIPE_DIR/scripts/pmd.py" resources)
[ "${#RESOURCES[@]}" = "221" ] || { echo "FATAL: expected 221 pinned files, got ${#RESOURCES[@]}" >&2; exit 1; }
pinned_bytes=0
for line in "${RESOURCES[@]}"; do
  read -r rel size sha <<< "$line"
  grep -qx "$sha $rel" "$SUMS" || { echo "FATAL: release SHA256SUMS.txt does not vouch for pinned $rel" >&2; exit 1; }
  pinned_bytes=$((pinned_bytes + size))
done
[ "$pinned_bytes" = "103920840" ] || { echo "FATAL: pinned byte total $pinned_bytes != 103920840" >&2; exit 1; }
echo "pinned_scope_ok files=${#RESOURCES[@]} bytes=$pinned_bytes"

n=0
for line in "${RESOURCES[@]}"; do
  read -r rel size sha <<< "$line"
  fetch_file "$rel" "$size" "$sha"
  n=$((n + 1))
  if [ $((n % 20)) = 0 ]; then echo "[$(date -Is)] progress files=$n/${#RESOURCES[@]}"; fi
done

python3 -I "$RECIPE_DIR/scripts/pmd.py" check-downloads --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
