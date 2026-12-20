#!/usr/bin/env bash
# Fetch the 109 pinned CE01ISSM ZPLSC-C (ASL AZFP) hourly .01A files listed in
# sources.tsv (14 recovered deployments, 2016-2025) and reject anything that
# is not a complete 240-ping AZFP file with the pinned setting key
# (flag 0xFD02, 4 raw uint16 channels x 2,650 bins, 64 kHz, 1000 us,
# 38/125/200/455 kHz, ping period 3 s, the deployment's serial).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_ce01issm_zplsc_azfp_125khz_echo_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ooi-zplsc-download/1.0"
EXPECTED_FILES=109
EXPECTED_BYTES=557835840

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/azfp.py" selftest

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
PLAN_TMP="$PLAN.part"
printf 'deployment\tserial\tfilename\tsize_bytes\tetag\tsha256\turl\n' > "$PLAN_TMP"

count=0
total=0
# Tab is IFS whitespace in bash, so empty columns (blank sha256) would collapse;
# translate to the non-whitespace unit separator before splitting.
while IFS=$'\037' read -r dep serial filename size_bytes etag last_modified pinned_sha url; do
  [[ "$dep" != "deployment" ]] || continue
  mkdir -p "$DOWNLOAD_DIR/$dep"
  target="$DOWNLOAD_DIR/$dep/$filename"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit $dep/$filename"
  else
    rm -f "$target"
    # Confirm the upstream object is still the pinned one (nginx ETag = mtime-size).
    remote_etag="$(curl --globoff --silent --show-error --fail --location --head --max-time 60 \
      --retry 5 --retry-delay 5 --retry-all-errors --user-agent "$UA" "$url" \
      | tr -d '\r' | awk -F': ' 'tolower($1)=="etag"{gsub(/"/,"",$2); print $2}' | tail -1)"
    if [[ "$remote_etag" != "$etag" ]]; then
      echo "ETag mismatch $dep/$filename expected=$etag remote=$remote_etag" >&2
      exit 1
    fi
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then
      rm -f "$part"
    fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" != "$size_bytes" ]]; then
      echo "fetch $dep/$filename bytes=$size_bytes"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch $dep/$filename expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    mv "$part" "$target"
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "$pinned_sha" && "$sha" != "$pinned_sha" ]]; then
    echo "sha256 mismatch $dep/$filename expected=$pinned_sha actual=$sha; removing" >&2
    rm -f "$target"
    exit 1
  fi
  if ! python3 -I "$RECIPE_DIR/scripts/azfp.py" check-file --file "$target" --serial "$serial"; then
    echo "semantic validation failed $dep/$filename; removing $target" >&2
    rm -f "$target"
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$dep" "$serial" "$filename" "$size_bytes" "$etag" "$sha" "$url" >> "$PLAN_TMP"
  count=$((count + 1))
  total=$((total + size_bytes))
done < <(tr '\t' '\037' < "$RECIPE_DIR/sources.tsv")

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$total" == "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $total" >&2; exit 1; }
mv "$PLAN_TMP" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
