#!/usr/bin/env bash
# Fetch one calendar-2024 WebTRIS Daily report (15-minute rows) per pinned
# MIDAS motorway site in sites.tsv. The raw gzip body is stored (no
# --compressed), then validated semantically (gzip magic, JSON, Header
# row_count 35040, dates, exact (Report Date, Time Interval) template, Site
# Name == pinned name). Invalid payloads are deleted so a re-run refetches them.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="webtris_midas_motorway_15min_avg_speed_mph_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://webtris.nationalhighways.co.uk/api/v1/reports/Daily"
UA="openzl-public-datasets-collection/1.0"
HELPER="$RECIPE_DIR/scripts/webtris.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

fetch() {  # fetch <site_id> <part>; prints HTTP code
  curl --globoff --silent --show-error --location \
    --retry 5 --retry-delay 10 --retry-all-errors \
    --connect-timeout 60 --speed-limit 1024 --speed-time 120 --max-time 900 \
    --max-filesize 20000000 \
    --user-agent "$UA" --header "Accept-Encoding: gzip" --header "Accept: application/json" \
    --write-out '%{http_code}' --output "$2" \
    "$API?sites=$1&start_date=01012024&end_date=31122024&page=1&page_size=40000"
}

n=0; fetched=0; cached=0; invalid=0
while IFS=$'\t' read -r site_id site_name _rest; do
  [[ "$site_id" != "site_id" ]] || continue
  n=$((n + 1))
  target="$DOWNLOAD_DIR/site_${site_id}_2024_daily.json.gz"
  if [[ -s "$target" ]]; then
    cached=$((cached + 1))
    continue
  fi
  part="$target.part"
  ok=0
  for attempt in 1 2 3; do
    rm -f "$part"
    code="$(fetch "$site_id" "$part" || true)"
    if [[ "$code" == "200" && -s "$part" ]] && python3 -I "$HELPER" check-one "$part" "$site_id" "$site_name"; then
      ok=1; break
    fi
    echo "attempt $attempt failed site=$site_id name=$site_name http=$code bytes=$(stat -c %s "$part" 2>/dev/null || echo 0)"
    sleep $((20 * attempt))
  done
  if [[ "$ok" == 1 ]]; then
    mv "$part" "$target"
    fetched=$((fetched + 1))
    echo "fetched [$n] site=$site_id name=$site_name bytes=$(stat -c %s "$target")"
  else
    rm -f "$part"
    invalid=$((invalid + 1))
    echo "REJECTED site=$site_id name=$site_name after 3 attempts"
  fi
  sleep 1
done < "$RECIPE_DIR/sites.tsv"

echo "[$(date -Is)] pinned=$n fetched=$fetched cached=$cached rejected=$invalid"
echo "[$(date -Is)] re-validating every payload"
python3 -I "$HELPER" check-all --data-root "$DATA_ROOT" --sites "$RECIPE_DIR/sites.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
