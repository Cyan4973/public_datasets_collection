#!/usr/bin/env bash
# Download the 318 pinned Cloudnet "classification" product files of Juelich
# (JOYCE), 2021-01-01 .. 2021-11-16 (MIRA-35 radar, 413-gate grid), listed in
# sources.tsv.
#
# 1. One files-API listing request (about 0.5 MB) for all 2021 Juelich
#    classification files; every pinned uuid must be present with the pinned
#    filename, date, size, sha256 checksum, coverage and downloadUrl, and
#    volatile=false, legacy=false, no tombstone (scripts/classif.py
#    check-listing).  This is also the liveness check: the download endpoint
#    ignores HTTP Range (a range GET returns the whole file with status 200),
#    so no range probes and no curl -C - resume are used.
# 2. Each file (78 KB .. 0.3 MB) is fetched whole into a fresh .part file and
#    accepted only if its size and SHA-256 match the pin and it decodes to a
#    valid target_classification matrix (pinned instrument set, height grid,
#    codes 0..10; scripts/classif.py check-file).  Otherwise it is discarded
#    and re-fetched (up to MAX_TRIES times).  Verified files are kept on re-runs.
# Anonymous HTTPS only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cloudnet_juelich_target_classification_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://cloudnet.fmi.fi/api"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/classif.py"
EXPECTED=318
MAX_TRIES=4
UA="openzl-public-datasets-cloudnet/1.0"

mkdir -p "$DOWNLOAD_DIR/nc" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

# 1. Files-API listing, re-fetched every run.
listing="$DOWNLOAD_DIR/meta/files_classification_juelich_2021.json"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors --max-time 300 \
  --user-agent "$UA" --output "$listing.part" \
  "$API/files?product=classification&site=juelich&dateFrom=2021-01-01&dateTo=2021-12-31"
mv "$listing.part" "$listing"
python3 -I "$PY" check-listing --sources "$SOURCES" --listing "$listing"

# 2. Whole-file fetches with size + sha256 + decode validation.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r day uuid filename size _sha _cov _cat _radar; do
  out="$DOWNLOAD_DIR/nc/$filename"
  if [ -f "$out" ]; then
    if python3 -I "$PY" check-file --sources "$SOURCES" --date "$day" --file "$out" >/dev/null; then
      continue
    fi
    echo "discarding invalid local copy of $day"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    rm -f "$out.part"
    if curl --fail --silent --show-error --location \
        --retry 3 --retry-delay 10 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$out.part" \
        "$API/download/product/$uuid/$filename"; then
      if python3 -I "$PY" check-file --sources "$SOURCES" --date "$day" --file "$out.part"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
    fi
    echo "attempt $try for $day (size $size) failed; retrying"
    sleep 10
  done
  rm -f "$out.part"
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $day after $MAX_TRIES tries" >&2
    exit 1
  fi
done

count="$(find "$DOWNLOAD_DIR/nc" -maxdepth 1 -name '*_juelich_classification.nc' | wc -l)"
if [ "$count" != "$EXPECTED" ]; then
  echo "FATAL: expected $EXPECTED files, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
