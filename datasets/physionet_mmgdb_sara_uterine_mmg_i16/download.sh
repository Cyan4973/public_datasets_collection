#!/usr/bin/env bash
# Fetch the 25 uterine MMG WFDB recordings (.hea + .dat) of the PhysioNet MMG
# Database v1.0.0 plus RECORDS and SHA256SUMS.txt, then validate every file
# against the pinned checksum list and the expected WFDB header layout.
# The 'sensorpositions' record (sensor geometry, not signal) and the two
# figure PNGs are not fetched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="physionet_mmgdb_sara_uterine_mmg_i16"
BASE_URL="https://physionet.org/files/mmgdb/1.0.0"
PROJECT_PAGE="https://physionet.org/content/mmgdb/1.0.0/"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
# sha256 of the official SHA256SUMS.txt of mmgdb 1.0.0 (55 entries); it
# transitively pins RECORDS and every .hea/.dat file.
SHA256SUMS_SHA256="0c4123d133f2d0b38a75ec8d7845fbc406bbf07ad7341bdd226c8e491fb45426"
EXPECTED_RECORDS=25

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL data_root=$DATA_ROOT"

curl_get() {
  # curl_get <url> <target> <max_bytes>
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$3" -C - --output "$2" "$1"
}

expected_sha() {
  awk -v name="$1" '$2 == name {print $1}' "$DOWNLOAD_DIR/SHA256SUMS.txt"
}

fetch() {
  # fetch <file name under BASE_URL> <max_bytes>; verifies against SHA256SUMS.txt
  # when the list is present, deleting a bad file so a re-run fetches it again.
  local name="$1" max_bytes="$2"
  local target="$DOWNLOAD_DIR/$name"
  if [[ ! -s "$target" ]]; then
    if ! curl_get "$BASE_URL/$name" "$target.part" "$max_bytes"; then
      echo "retrying from scratch: $name"
      rm -f "$target.part"
      curl_get "$BASE_URL/$name" "$target.part" "$max_bytes"
    fi
    mv -f "$target.part" "$target"
  fi
  if [[ "$name" != "SHA256SUMS.txt" ]]; then
    local want got
    want="$(expected_sha "$name")"
    got="$(sha256sum "$target" | cut -d' ' -f1)"
    if [[ -z "$want" || "$got" != "$want" ]]; then
      echo "checksum mismatch for $name: $got != ${want:-<not listed>}" >&2
      rm -f "$target"
      exit 1
    fi
  fi
}

fetch "SHA256SUMS.txt" 100000
actual_sums="$(sha256sum "$DOWNLOAD_DIR/SHA256SUMS.txt" | cut -d' ' -f1)"
if [[ "$actual_sums" != "$SHA256SUMS_SHA256" ]]; then
  echo "SHA256SUMS.txt changed upstream: $actual_sums != $SHA256SUMS_SHA256" >&2
  rm -f "$DOWNLOAD_DIR/SHA256SUMS.txt"
  exit 1
fi
fetch "RECORDS" 10000

mapfile -t RECORDS < <(sed -e 's/\r$//' -e '/^[[:space:]]*$/d' -e '/^sensorpositions$/d' "$DOWNLOAD_DIR/RECORDS")
if [[ "${#RECORDS[@]}" != "$EXPECTED_RECORDS" ]]; then
  echo "recording count changed: ${#RECORDS[@]} != $EXPECTED_RECORDS" >&2
  exit 1
fi

count=0
for record in "${RECORDS[@]}"; do
  if [[ ! "$record" =~ ^[0-9]{3}_[0-9]{2}w[0-9]d$ ]]; then
    echo "unexpected record entry: $record" >&2
    exit 1
  fi
  fetch "$record.hea" 100000
  fetch "$record.dat" 20000000
  count=$((count + 1))
  echo "[$(date -Is)] fetched records=$count/$EXPECTED_RECORDS ($record)"
done

# License evidence: the release has no LICENSE file; the project page names it.
LICENSE_PAGE="$DOWNLOAD_DIR/license_evidence/mmgdb_1.0.0_project_page.html"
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
