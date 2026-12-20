#!/usr/bin/env bash
# Fetch the 601 pinned SUNA-era NUTNR daily DCL logs (six OOI Coastal
# Endurance surface moorings, every 25th day of each deployment, 2017-2026;
# see sources.tsv, resolved by discover.sh) into
# $DATA_DIR/downloads/<id>/<SITE>/<DEPLOYMENT>/. Files are ~30 KB-1.3 MB, so
# curl runs from a generated config with 6 parallel transfers; each response's
# ETag is captured and must equal the pinned one. Re-runs skip complete files.
# Every file is checked for its pinned size and semantic validity (DCL text
# log, not an HTML/error page) and SHA-256 hashed into download_plan.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ooi_endurance_suna_nutnr_uv_spectrum_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ooi-nutnr-download/1.0"
SOURCES="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=601
EXPECTED_BYTES=446371181
MAX_PASSES=6

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

read -r nfiles nbytes < <(awk -F'\t' 'NR>1{n++; s+=$4} END{print n, s}' "$SOURCES")
if [[ "$nfiles" != "$EXPECTED_FILES" || "$nbytes" != "$EXPECTED_BYTES" ]]; then
  echo "sources.tsv mismatch: files=$nfiles bytes=$nbytes" >&2
  exit 1
fi

# Liveness: one-byte range GET on the first pinned file.
first_url="$(awk -F'\t' 'NR==2{print $7}' "$SOURCES")"
curl --silent --show-error --fail --location --range 0-0 --max-time 60 --retry 5 --retry-delay 5 \
  --user-agent "$UA" --output /dev/null "$first_url"

CFG="$DOWNLOAD_DIR/curl_missing.cfg"
pass=1
while :; do
  python3 -I "$RECIPE_DIR/scripts/nutnr.py" plan-missing \
    --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR" --out "$CFG" --user-agent "$UA"
  if [[ -s "$CFG" ]]; then
    echo "[$(date -Is)] pass $pass: fetching $(grep -c '^url = ' "$CFG") files"
    # Per-transfer options (fail, retry 10, speed-limit 512 B/s over 120 s,
    # ETag capture via dump-header; no max-time) are written into the config.
    curl --silent --show-error --parallel --parallel-max 6 -K "$CFG" \
      || echo "curl exit $? on pass $pass (incomplete files are retried)"
  fi
  set +e
  python3 -I "$RECIPE_DIR/scripts/nutnr.py" finalize \
    --sources "$SOURCES" --download-dir "$DOWNLOAD_DIR" --plan "$DOWNLOAD_DIR/download_plan.tsv"
  rc=$?
  set -e
  if [[ "$rc" == 0 ]]; then
    break
  elif [[ "$rc" == 2 && "$pass" -lt "$MAX_PASSES" ]]; then
    pass=$((pass + 1))
    sleep 10
  else
    echo "download failed (finalize rc=$rc, pass $pass)" >&2
    exit 1
  fi
done
rm -f "$CFG"

read -r pfiles pbytes < <(awk -F'\t' 'NR>1{n++; s+=$4} END{print n, s}' "$DOWNLOAD_DIR/download_plan.tsv")
[[ "$pfiles" == "$EXPECTED_FILES" && "$pbytes" == "$EXPECTED_BYTES" ]] || {
  echo "download_plan.tsv mismatch: files=$pfiles bytes=$pbytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$pfiles bytes=$pbytes"
