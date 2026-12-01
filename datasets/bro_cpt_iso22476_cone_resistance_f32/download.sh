#!/usr/bin/env bash
# Fetch the pinned BRO CPT objects listed in sources.tsv (3,124 IMBRO
# ISO22476D1 soundings registered 2024-01-01..2024-06-30 with >= 20 m
# penetration) from the public BRO CPT API, one IMBRO XML per sounding.
# Resumable: objects already present and valid are skipped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bro_cpt_iso22476_cone_resistance_f32"
OBJECT_URL="https://publiek.broservices.nl/sr/cpt/v1/objects"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
OBJ_DIR="$DOWNLOAD_DIR/objects"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bro-cpt-download/1.0"
EXPECTED_SOURCES=3124
PACE_SECONDS="${BRO_PACE_SECONDS:-0.2}"

mkdir -p "$OBJ_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

n_sources="$(tail -n +2 "$RECIPE_DIR/sources.tsv" | grep -c .)"
[[ "$n_sources" = "$EXPECTED_SOURCES" ]] || {
  echo "sources.tsv lists $n_sources objects, expected $EXPECTED_SOURCES" >&2; exit 1; }

# Cheap structural check of one object response; the full XML parse runs in
# the validate step below.
quick_ok() {
  local f="$1" id="$2"
  [[ -s "$f" ]] || return 1
  head -c 5 "$f" | grep -q '^<?xml' || return 1
  grep -q "<brocom:broId>$id</brocom:broId>" "$f" || return 1
  grep -q '<CPT_O ' "$f" || return 1
  grep -q '<brocom:qualityRegime>IMBRO</brocom:qualityRegime>' "$f" || return 1
  grep -q '>ISO22476D1</cptStandard>' "$f" || return 1
  grep -q '<cptcommon:cptResult>' "$f" || return 1
  tail -c 64 "$f" | grep -q '</dispatchDataResponse>' || return 1
}

fetched=0; cached=0; failed=0; i=0
while IFS=$'\t' read -r bro_id _rest; do
  [[ "$bro_id" != "bro_id" ]] || continue
  i=$((i + 1))
  target="$OBJ_DIR/$bro_id.xml"
  if quick_ok "$target" "$bro_id"; then
    cached=$((cached + 1)); continue
  fi
  rm -f "$target"
  code="$(curl --silent --show-error --globoff --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 --max-time 300 \
    --speed-limit 1024 --speed-time 60 --max-filesize 20000000 \
    --user-agent "$UA" -H 'Accept: application/xml' \
    --output "$target.part" --write-out '%{http_code}' \
    "$OBJECT_URL/$bro_id" || echo "curl_error")"
  if [[ "$code" = 200 ]] && quick_ok "$target.part" "$bro_id"; then
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  else
    echo "reject $bro_id http=$code bytes=$(stat -c %s "$target.part" 2>/dev/null || echo 0) head=$(head -c 160 "$target.part" 2>/dev/null | tr -d '\n')" >&2
    rm -f "$target.part"
    failed=$((failed + 1))
  fi
  if (( i % 200 == 0 )); then
    echo "[$(date -Is)] progress $i/$n_sources fetched=$fetched cached=$cached failed=$failed bytes=$(du -sb "$OBJ_DIR" | cut -f1)"
  fi
  sleep "$PACE_SECONDS"
done < "$RECIPE_DIR/sources.tsv"

echo "fetch pass done fetched=$fetched cached=$cached failed=$failed"
if (( failed > 0 )); then
  echo "$failed objects failed; re-run download.sh to resume" >&2
  exit 1
fi

python3 -I "$RECIPE_DIR/scripts/bro_cpt.py" validate \
  --sources "$RECIPE_DIR/sources.tsv" --objects "$OBJ_DIR" \
  --manifest-out "$DOWNLOAD_DIR/download_manifest.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID objects=$n_sources bytes=$(du -sb "$OBJ_DIR" | cut -f1)"
