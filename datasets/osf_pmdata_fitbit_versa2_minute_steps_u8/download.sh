#!/usr/bin/env bash
# Fetch only pmdata/pNN/fitbit/steps.json (16 files, 78,809,287 bytes) from
# OSF node vx4bk (PMData, CC BY 4.0). The files are located by walking the OSF
# API folder listing (pmdata -> pNN -> fitbit -> steps.json) at run time; the
# discovered size and sha256 must equal the pins in scripts/pmdata_steps.py.
# datasets.simula.no is not used (broken TLS chain).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="osf_pmdata_fitbit_versa2_minute_steps_u8"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
API_DIR="$DOWNLOAD_DIR/osf_api"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-pmdata-steps-download/1.0"
PY=(python3 -I "$RECIPE_DIR/scripts/pmdata_steps.py")

mkdir -p "$DOWNLOAD_DIR" "$API_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

ROOT_LISTING_URL="https://api.osf.io/v2/nodes/vx4bk/files/osfstorage/5e99d05ef135350590d5316d/"

api_get() { # url output
  curl --fail --location --silent --show-error --globoff \
    --retry 8 --retry-delay 5 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$2.part" "$1?page[size]=100"
  mv "$2.part" "$2"
}

api_get "$ROOT_LISTING_URL" "$API_DIR/pmdata.json"

while read -r pid size sha; do
  pdir="$DOWNLOAD_DIR/$pid"
  mkdir -p "$pdir"
  p_href="$("${PY[@]}" osf-child --listing "$API_DIR/pmdata.json" --name "$pid")"
  api_get "$p_href" "$API_DIR/$pid.json"
  f_href="$("${PY[@]}" osf-child --listing "$API_DIR/$pid.json" --name fitbit)"
  api_get "$f_href" "$API_DIR/${pid}_fitbit.json"
  read -r osf_size osf_sha url < <("${PY[@]}" osf-steps --listing "$API_DIR/${pid}_fitbit.json")
  if [[ "$osf_size" != "$size" || "$osf_sha" != "$sha" ]]; then
    echo "OSF metadata for $pid/fitbit/steps.json changed: size=$osf_size sha256=$osf_sha (pinned $size $sha)" >&2
    exit 1
  fi

  target="$pdir/steps.json"
  if [[ -s "$target" ]] && [[ "$(stat -c %s "$target")" = "$size" ]] \
     && [[ "$(sha256sum "$target" | awk '{print $1}')" = "$sha" ]]; then
    echo "cache_hit $pid bytes=$size"
    continue
  fi
  rm -f "$target"
  echo "fetch $pid bytes=$size url=$url"
  # osf.io/download/<id>/ redirects to a short-lived signed storage URL; every
  # curl invocation (and every retry) re-resolves it from the stable URL.
  for attempt in 1 2 3 4 5; do
    if curl --fail --location --silent --show-error -C - \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" --output "$target.part" "$url"; then
      break
    fi
    echo "curl attempt $attempt failed for $pid; resuming" >&2
    sleep 10
  done
  actual="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
  if [[ "$actual" != "$size" ]]; then
    echo "size mismatch $pid expected=$size actual=$actual" >&2
    exit 1
  fi
  got="$(sha256sum "$target.part" | awk '{print $1}')"
  if [[ "$got" != "$sha" ]]; then
    echo "sha256 mismatch $pid got=$got pinned=$sha; removing" >&2
    rm -f "$target.part"
    exit 1
  fi
  mv "$target.part" "$target"
  echo "sha256_ok $pid"
done < <("${PY[@]}" pins)

# Semantic validation: every file parses as a JSON list of {dateTime, value}
# records with non-negative integer-string values <= 255.
"${PY[@]}" check-download --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
