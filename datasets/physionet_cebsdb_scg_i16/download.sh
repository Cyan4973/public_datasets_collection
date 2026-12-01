#!/usr/bin/env bash
# Fetch the 21 distinct 5-minute CEBS session records (b001 and p001-p020:
# .hea + .dat), RECORDS, SHA256SUMS.txt and the b002-b020 headers (evidence
# only) from PhysioNet's official open S3 mirror of cebsdb 1.0.0, then validate
# every file against the pinned checksum list and the WFDB header semantics.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_cebsdb_scg_i16"
BASE_URL="https://physionet-open.s3.amazonaws.com/cebsdb/1.0.0"
PROJECT_PAGE="https://physionet.org/content/cebsdb/1.0.0/"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# sha256 of the official SHA256SUMS.txt of cebsdb 1.0.0 (185 entries); it
# transitively pins RECORDS and every .hea/.dat file.
SHA256SUMS_SHA256="75db8c9b809ef307aabeff2c0d1b780e1bb80d4df1044272ba0f980ed06f205e"
KEPT_RECORDS=(b001 p001 p002 p003 p004 p005 p006 p007 p008 p009 p010
  p011 p012 p013 p014 p015 p016 p017 p018 p019 p020)

mkdir -p "$DOWNLOAD_DIR/duplicate_b_headers" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL data_root=$DATA_ROOT"

curl_get() {
  # curl_get <url> <target> <max_bytes>
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$3" -C - --output "$2" "$1"
}

fetch() {
  # fetch <relative path under BASE_URL> <target> <max_bytes>
  local relative="$1" target="$2" max_bytes="$3"
  if [[ -s "$target" ]]; then
    return 0
  fi
  if ! curl_get "$BASE_URL/$relative" "$target.part" "$max_bytes"; then
    echo "retrying from scratch: $relative"
    rm -f "$target.part"
    curl_get "$BASE_URL/$relative" "$target.part" "$max_bytes"
  fi
  mv -f "$target.part" "$target"
}

# Liveness: one-byte range GET.
if ! curl --fail --silent --show-error --location --max-time 60 -r 0-0 -o /dev/null "$BASE_URL/RECORDS"; then
  echo "source unreachable: $BASE_URL" >&2
  exit 1
fi

fetch "SHA256SUMS.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" 100000
actual_sums="$(sha256sum "$DOWNLOAD_DIR/SHA256SUMS.txt" | cut -d' ' -f1)"
if [[ "$actual_sums" != "$SHA256SUMS_SHA256" ]]; then
  echo "SHA256SUMS.txt changed upstream: $actual_sums != $SHA256SUMS_SHA256" >&2
  rm -f "$DOWNLOAD_DIR/SHA256SUMS.txt"
  exit 1
fi

check_sum() {
  # check_sum <name in SHA256SUMS> <local file>
  local expected actual
  expected="$(awk -v n="$1" '$2 == n {print $1}' "$DOWNLOAD_DIR/SHA256SUMS.txt")"
  actual="$(sha256sum "$2" | cut -d' ' -f1)"
  if [[ -z "$expected" || "$actual" != "$expected" ]]; then
    echo "$1 does not match SHA256SUMS.txt: $actual != $expected" >&2
    rm -f "$2"
    exit 1
  fi
}

fetch "RECORDS" "$DOWNLOAD_DIR/RECORDS" 10000
check_sum RECORDS "$DOWNLOAD_DIR/RECORDS"

count=0
for record in "${KEPT_RECORDS[@]}"; do
  fetch "$record.hea" "$DOWNLOAD_DIR/$record.hea" 10000
  check_sum "$record.hea" "$DOWNLOAD_DIR/$record.hea"
  fetch "$record.dat" "$DOWNLOAD_DIR/$record.dat" 13000000
  check_sum "$record.dat" "$DOWNLOAD_DIR/$record.dat"
  count=$((count + 1))
  echo "[$(date -Is)] fetched records=$count/${#KEPT_RECORDS[@]} ($record)"
done

# Headers of b002-b020 (whose .dat files duplicate p002-p020); evidence only.
for n in $(seq -f '%03g' 2 20); do
  fetch "b$n.hea" "$DOWNLOAD_DIR/duplicate_b_headers/b$n.hea" 10000
  check_sum "b$n.hea" "$DOWNLOAD_DIR/duplicate_b_headers/b$n.hea"
done

# License evidence: the release has no LICENSE file; the project page names it.
LICENSE_PAGE="$DOWNLOAD_DIR/license_evidence/cebsdb_1.0.0_project_page.html"
mkdir -p "$(dirname "$LICENSE_PAGE")"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 2000000 --output "$LICENSE_PAGE.part" "$PROJECT_PAGE"
mv -f "$LICENSE_PAGE.part" "$LICENSE_PAGE"
for needle in "Open Data Commons Attribution License v1.0" "Anyone can access the files"; do
  if ! grep -q -F "$needle" "$LICENSE_PAGE"; then
    echo "project page no longer states: $needle" >&2
    exit 1
  fi
done
echo "license evidence ok: $PROJECT_PAGE names Open Data Commons Attribution License v1.0"

python3 "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
