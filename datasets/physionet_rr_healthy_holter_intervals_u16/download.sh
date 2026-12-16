#!/usr/bin/env bash
# Fetch the 147 subject RR-interval text files of PhysioNet "RR interval time
# series from healthy subjects" v1.0.0 plus SHA256SUMS.txt and LICENSE.txt from
# PhysioNet's official open S3 mirror, check every file against the pinned
# checksum list, keep the project page as license evidence, and validate the
# payload semantically (strict integer tokens, 1..65535).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_rr_healthy_holter_intervals_u16"
BASE_URL="https://physionet-open.s3.amazonaws.com/rr-interval-healthy-subjects/1.0.0"
PROJECT_PAGE="https://physionet.org/content/rr-interval-healthy-subjects/1.0.0/"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# sha256 of the official SHA256SUMS.txt of rr-interval-healthy-subjects 1.0.0
# (149 entries, 11,000 bytes; byte-identical on physionet.org and the S3
# mirror, checked 2026-12-16). It transitively pins every data file.
SHA256SUMS_SHA256="569d6d3e4f9b33fbe22400341cfbc84e273dd12b90a294c81da431ef5d0e745e"
EXPECTED_FILES=147

mkdir -p "$DOWNLOAD_DIR/rr" "$DOWNLOAD_DIR/license_evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL data_root=$DATA_ROOT"

curl_get() {
  # curl_get <url> <target> <max_bytes>
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$3" -C - --output "$2" "$1"
}

sha_of() { sha256sum "$1" | cut -d' ' -f1; }

fetch_checked() {
  # fetch_checked <name under BASE_URL> <local path> <max_bytes> <expected sha256 or "">
  local name="$1" target="$2" max_bytes="$3" expected="$4"
  if [[ -s "$target" ]]; then
    if [[ -z "$expected" || "$(sha_of "$target")" == "$expected" ]]; then
      return 0
    fi
    echo "stale or corrupt local copy, refetching: $name"
    rm -f "$target"
  fi
  local attempt
  for attempt in 1 2; do
    if curl_get "$BASE_URL/$name" "$target.part" "$max_bytes"; then
      if [[ -z "$expected" || "$(sha_of "$target.part")" == "$expected" ]]; then
        mv -f "$target.part" "$target"
        return 0
      fi
      echo "sha256 mismatch for $name (attempt $attempt)" >&2
    else
      echo "transfer failed for $name (attempt $attempt)" >&2
    fi
    rm -f "$target.part"
  done
  echo "could not fetch a valid copy of $name" >&2
  exit 1
}

fetch_checked "SHA256SUMS.txt" "$DOWNLOAD_DIR/SHA256SUMS.txt" 100000 "$SHA256SUMS_SHA256"
SUMS="$DOWNLOAD_DIR/SHA256SUMS.txt"

license_sha="$(awk '$2 == "LICENSE.txt" {print $1}' "$SUMS")"
fetch_checked "LICENSE.txt" "$DOWNLOAD_DIR/LICENSE.txt" 100000 "$license_sha"
if ! grep -q -F "Creative Commons Attribution 4.0 International Public License" "$DOWNLOAD_DIR/LICENSE.txt"; then
  echo "LICENSE.txt is not the CC BY 4.0 legal code" >&2
  exit 1
fi

mapfile -t ENTRIES < <(awk '$2 ~ /^[0-9]+\.txt$/ {print $1 " " $2}' "$SUMS")
if [[ "${#ENTRIES[@]}" != "$EXPECTED_FILES" ]]; then
  echo "subject file count in SHA256SUMS.txt changed: ${#ENTRIES[@]} != $EXPECTED_FILES" >&2
  exit 1
fi

count=0
for entry in "${ENTRIES[@]}"; do
  sha="${entry%% *}"
  name="${entry#* }"
  fetch_checked "$name" "$DOWNLOAD_DIR/rr/$name" 2000000 "$sha"
  count=$((count + 1))
  if (( count % 25 == 0 )); then
    echo "[$(date -Is)] fetched subject files=$count/$EXPECTED_FILES"
  fi
done
echo "[$(date -Is)] fetched subject files=$count/$EXPECTED_FILES"

# License evidence: the project page names the license and the version DOI.
LICENSE_PAGE="$DOWNLOAD_DIR/license_evidence/rr-interval-healthy-subjects_1.0.0_project_page.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
  --max-filesize 4000000 --output "$LICENSE_PAGE.part" "$PROJECT_PAGE"
mv -f "$LICENSE_PAGE.part" "$LICENSE_PAGE"
for needle in "Creative Commons Attribution 4.0 International Public License" "Anyone can access the files" "10.13026/51yd-d219"; do
  if ! grep -q -F "$needle" "$LICENSE_PAGE"; then
    echo "project page no longer states: $needle" >&2
    exit 1
  fi
done
echo "license evidence ok: $PROJECT_PAGE names CC BY 4.0 and DOI 10.13026/51yd-d219"

python3 -I "$RECIPE_DIR/scripts/validate_download.py" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
