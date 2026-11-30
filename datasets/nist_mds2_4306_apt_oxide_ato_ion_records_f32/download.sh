#!/usr/bin/env bash
# Fetch the pinned NIST mds2-4306 resources listed in sources.tsv:
# ReadMe.txt, the five HR experiment CSVs, and 30 HR (LEAP 4000X HR) ATO files.
# Every file is checked against the RMM-published size and SHA-256; ATO files
# must also carry a little-endian version-3 header and an 8 + k*56 byte size.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="nist_mds2_4306_apt_oxide_ato_ion_records_f32"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-nist-apt-download/1.0"
EXPECTED_FILES=36
EXPECTED_ATO=30
EXPECTED_BYTES=814834630

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Liveness: one-byte range GET on the first ATO resource (follows the S3 cache redirect).
first_url="$(awk -F'\t' 'NR > 1 && $1 == "ato" {print $11; exit}' "$RECIPE_DIR/sources.tsv")"
curl --globoff -fsSL --max-time 60 --retry 3 --user-agent "$UA" -r 0-0 -o /dev/null "$first_url" \
  || { echo "liveness check failed for $first_url" >&2; exit 1; }

count=0
ato_count=0
total=0
# Columns: 1 kind, 8 size_bytes, 9 sha256, 10 local_name, 11 url (awk keeps empty fields).
while IFS=$'\t' read -r kind size_bytes sha256 local_name url; do
  target="$DOWNLOAD_DIR/$local_name"
  if [[ -f "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]] \
    && [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha256" ]]; then
    echo "cache_hit kind=$kind bytes=$size_bytes file=$local_name"
  else
    rm -f "$target"
    part="$target.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size_bytes )); then
      rm -f "$part"
    fi
    if [[ -f "$part" ]] && [[ "$(stat -c %s "$part")" = "$size_bytes" ]]; then
      echo "resume_complete kind=$kind bytes=$size_bytes file=$local_name"
    else
      echo "fetch kind=$kind bytes=$size_bytes file=$local_name"
      curl --globoff --fail --location --silent --show-error \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize $((size_bytes + 1)) \
        --user-agent "$UA" --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch file=$local_name expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    actual_sha="$(sha256sum "$part" | awk '{print $1}')"
    if [[ "$actual_sha" != "$sha256" ]]; then
      echo "SHA-256 mismatch file=$local_name expected=$sha256 actual=$actual_sha" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
  fi
  if [[ "$kind" = "ato" ]]; then
    python3 "$RECIPE_DIR/scripts/apt_ato.py" check-ato "$target"
    ato_count=$((ato_count + 1))
  elif [[ "$kind" = "csv" ]]; then
    head -c 200 "$target" | grep -q "Reconstruction Name" \
      || { echo "CSV header missing in $local_name" >&2; exit 1; }
  else
    grep -q "mds2-4306" "$target" || { echo "ReadMe does not mention mds2-4306" >&2; exit 1; }
  fi
  count=$((count + 1))
  total=$((total + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $1 "\t" $8 "\t" $9 "\t" $10 "\t" $11}' "$RECIPE_DIR/sources.tsv")

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$ato_count" = "$EXPECTED_ATO" ]] || { echo "unexpected ATO count $ato_count" >&2; exit 1; }
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $total" >&2; exit 1; }

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count ato=$ato_count bytes=$total"
