#!/usr/bin/env bash
# Fetch one COSMOS-UK API 30-min CSV (ZIP) per pinned site holding the ten
# buried-TDT volumetric water content parameters tdt1_vwc..tdt10_vwc for the
# complete calendar years 2013-2025. Network I/O is curl only; Python only
# validates the payloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ukceh_cosmos_uk_tdt_soil_vwc_30min_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SITE_DIR="$DOWNLOAD_DIR/sites"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SITES="$RECIPE_DIR/sites_20261216.tsv"
SITES_SHA256="becaa63c323ccef2f5be39efde0c86ac41c91aeac9190acba69a1aeef460b6e0"
CHECKER="$RECIPE_DIR/scripts/cosmos_tdt.py"
API="https://cosmos-api.ceh.ac.uk/collections/30M"
DATETIME="2013-01-01T00:00:00Z/2025-12-31T23:30:00Z"
PARAMS="tdt1_vwc,tdt2_vwc,tdt3_vwc,tdt4_vwc,tdt5_vwc,tdt6_vwc,tdt7_vwc,tdt8_vwc,tdt9_vwc,tdt10_vwc"
UA="openzl-public-datasets-cosmos-uk-download/1.0"
SLEEP_SECONDS="${COSMOS_SLEEP_SECONDS:-3}"
EXPECTED_SITES=51
MIN_DATA_SITES=45

mkdir -p "$SITE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$CHECKER" selftest

actual="$(sha256sum "$SITES" | awk '{print $1}')"
[[ "$actual" == "$SITES_SHA256" ]] || { echo "pinned site list changed: $actual" >&2; exit 1; }
[[ "$(head -n 1 "$SITES")" == $'site_id\tsite_name\tfirst_datetime\tdecommissioned' ]] || { echo "bad site list header" >&2; exit 1; }

fetch() {  # url target
  curl --globoff --fail --silent --show-error --location \
    --retry 5 --retry-delay 10 --retry-all-errors --connect-timeout 30 --max-time 900 \
    --max-filesize 50000000 --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# Live site list, for provenance only: the recipe scope is the pinned list.
live="$DOWNLOAD_DIR/locations_live.json"
if fetch "$API/locations" "$live"; then
  python3 -I - "$live" "$SITES" <<'PY' || echo "warning: could not compare live site list"
import json, sys
live = {f["id"] for f in json.load(open(sys.argv[1]))["features"]}
pinned = {l.split("\t")[0] for l in open(sys.argv[2]).read().splitlines()[1:]}
print("live_site_list sites=%d missing_from_live=%s new_in_live=%s"
      % (len(live), sorted(pinned - live), sorted(live - pinned)))
PY
else
  echo "warning: live site list fetch failed (pinned list is authoritative)"
fi

plan_tmp="$DOWNLOAD_DIR/download_plan.tsv.tmp"
printf 'site_id\tstatus\trows\tbytes\tzip_sha256\tcontent_sha256\tfile\turl\n' > "$plan_tmp"
n=0; n_data=0; n_nodata=0; n_cached=0; bytes_total=0
while IFS=$'\t' read -r site name first decomm; do
  [[ "$site" == "site_id" ]] && continue
  [[ "$site" =~ ^[A-Z0-9]{5}$ ]] || { echo "bad site row: $site" >&2; exit 1; }
  n=$((n + 1))
  file="sites/${site}_30M_tdt_vwc_2013_2025.zip"
  target="$DOWNLOAD_DIR/$file"
  url="$API/locations/${site}?datetime=${DATETIME}&parameter-name=${PARAMS}&f=CSV"
  result=""
  if [[ -s "$target" ]]; then
    if result="$(python3 -I "$CHECKER" check "$target" "$site")"; then
      n_cached=$((n_cached + 1))
    else
      echo "cached file invalid ($result), refetching $file"
      rm -f "$target"; result=""
    fi
  fi
  attempt=0
  while [[ -z "$result" ]]; do
    attempt=$((attempt + 1))
    if ! fetch "$url" "$target"; then
      echo "transport failure site=$site attempt=$attempt"
      rm -f "$target.part"
    else
      sleep "$SLEEP_SECONDS"
      if result="$(python3 -I "$CHECKER" check "$target" "$site")"; then
        break
      fi
      echo "invalid payload site=$site attempt=$attempt: $result"
      mv "$target" "$LOG_DIR/rejected_${site}.zip.$attempt"
      result=""
    fi
    if (( attempt >= 3 )); then
      echo "site $site failed 3 times; aborting" >&2
      exit 1
    fi
    sleep 60
  done
  read -r status rows csha <<<"$result"
  size="$(stat -c %s "$target")"
  zsha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$status" == "data" ]]; then n_data=$((n_data + 1)); else n_nodata=$((n_nodata + 1)); echo "site=$site returned no TDT VWC values in range"; fi
  bytes_total=$((bytes_total + size))
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$site" "$status" "$rows" "$size" "$zsha" "$csha" "$file" "$url" >> "$plan_tmp"
  echo "[$(date -Is)] site=$site status=$status rows=$rows bytes=$size"
done < "$SITES"

[[ "$n" -eq "$EXPECTED_SITES" ]] || { echo "expected $EXPECTED_SITES pinned sites, saw $n" >&2; exit 1; }
(( n_data >= MIN_DATA_SITES )) || { echo "only $n_data sites returned TDT VWC data (< $MIN_DATA_SITES)" >&2; exit 1; }
mv "$plan_tmp" "$DOWNLOAD_DIR/download_plan.tsv"
echo "[$(date -Is)] download done dataset=$DATASET_ID sites=$n data=$n_data nodata=$n_nodata cached=$n_cached bytes=$bytes_total"
