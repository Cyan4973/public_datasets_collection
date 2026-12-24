#!/usr/bin/env bash
# Fetch the pinned Neotoma 'pollen' dataset payloads (one JSON per datasetid).
# Resumable and idempotent: ids already stored with a matching sha256 sidecar
# are skipped. Payloads are kept gzip-encoded as served.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="neotoma_fossil_pollen_spore_count_nisp_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
JSON_DIR="$DOWNLOAD_DIR/json"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.neotomadb.org/v2.0/data"
PIN="$RECIPE_DIR/pollen_dataset_ids.tsv"
PARALLEL="${NEOTOMA_PARALLEL:-2}"
DELAY="${NEOTOMA_DELAY_SECONDS:-0.3}"
UA="openzl-public-datasets-neotoma-pollen-download/1.0"

mkdir -p "$JSON_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID parallel=$PARALLEL delay=$DELAY"

CURL_COMMON=(--globoff --fail --silent --show-error --location
  --retry 10 --retry-delay 5 --connect-timeout 30
  --speed-limit 512 --speed-time 120
  --header "Accept-Encoding: gzip" --user-agent "$UA")

# 1. Live pollen dataset list: validated, used only for drift reporting.
LIST="$DOWNLOAD_DIR/pollen_datasets_list.json.gz"
if [[ ! -s "$LIST" ]]; then
  curl "${CURL_COMMON[@]}" --output "$LIST.part" "$API/datasets?datasettype=pollen&limit=10000"
  mv "$LIST.part" "$LIST"
fi
python3 -I "$RECIPE_DIR/scripts/list_drift.py" "$LIST" "$PIN" "$DOWNLOAD_DIR/list_drift.tsv"

# 2. One payload per pinned datasetid.
fetch_one() {
  local id="$1" gz="$JSON_DIR/$1.json.gz" sha="$JSON_DIR/$1.sha256" tmp out rc
  if [[ -s "$gz" && -s "$sha" ]]; then
    if [[ "$(gzip -dc "$gz" | sha256sum | awk '{print $1}')" == "$(cat "$sha")" ]]; then
      return 0
    fi
    echo "cache_invalid id=$id (refetch)"
    rm -f "$gz" "$sha"
  fi
  tmp="$gz.part"
  if ! curl "${CURL_COMMON[@]}" --max-time 900 --output "$tmp" "$API/downloads/$id"; then
    rm -f "$tmp"
    echo "gap id=$id reason=http_failure"
    printf '%s\thttp_failure\n' "$id" >> "$GAPS"
    sleep "$DELAY"
    return 0
  fi
  rc=0
  out="$(python3 -I "$VALIDATOR" "$tmp" "$id")" || rc=$?
  if [[ "$rc" == 0 && "$out" =~ ^[0-9a-f]{64}$ ]]; then
    mv "$tmp" "$gz"
    printf '%s\n' "$out" > "$sha.part"
    mv "$sha.part" "$sha"
    echo "fetched id=$id gz_bytes=$(stat -c %s "$gz")"
  else
    rm -f "$tmp"
    echo "gap id=$id reason=${out:-validator_rc_$rc}"
    printf '%s\t%s\n' "$id" "${out:-validator_rc_$rc}" >> "$GAPS"
  fi
  sleep "$DELAY"
}
export -f fetch_one
export JSON_DIR API DELAY UA
export VALIDATOR="$RECIPE_DIR/scripts/validate_payload.py"
CURL_COMMON_STR="$(printf '%q ' "${CURL_COMMON[@]}")"
export CURL_COMMON_STR

ids_file="$DOWNLOAD_DIR/pinned_ids.txt"
tail -n +2 "$PIN" | cut -f1 > "$ids_file"
pinned_count="$(wc -l < "$ids_file")"

for pass in 1 2; do
  export GAPS="$DOWNLOAD_DIR/gaps.pass$pass.tsv"
  : > "$GAPS"
  echo "[$(date -Is)] pass $pass over $pinned_count pinned ids"
  # bash arrays cannot be exported; rebuild CURL_COMMON inside each worker.
  xargs -a "$ids_file" -P "$PARALLEL" -n 1 bash -c \
    'eval "CURL_COMMON=($CURL_COMMON_STR)"; fetch_one "$1"' _
  echo "[$(date -Is)] pass $pass gaps=$(wc -l < "$GAPS")"
done
cp "$DOWNLOAD_DIR/gaps.pass2.tsv" "$DOWNLOAD_DIR/gaps.tsv"

# 3. Download manifest: per-dataset gzip size and sha256 of the decoded JSON.
manifest="$DOWNLOAD_DIR/download_manifest.tsv"
printf 'datasetid\tgz_bytes\tjson_sha256\n' > "$manifest.part"
stored=0
gz_total=0
while read -r id; do
  if [[ -s "$JSON_DIR/$id.json.gz" && -s "$JSON_DIR/$id.sha256" ]]; then
    size="$(stat -c %s "$JSON_DIR/$id.json.gz")"
    printf '%s\t%s\t%s\n' "$id" "$size" "$(cat "$JSON_DIR/$id.sha256")" >> "$manifest.part"
    stored=$((stored + 1))
    gz_total=$((gz_total + size))
  fi
done < "$ids_file"
mv "$manifest.part" "$manifest"

echo "pinned=$pinned_count stored=$stored gaps=$(wc -l < "$DOWNLOAD_DIR/gaps.tsv") gz_bytes=$gz_total"
cut -f2 "$DOWNLOAD_DIR/gaps.tsv" | sed 's/:.*//' | sort | uniq -c || true
# Tolerate embargo/drift gaps, but a large shortfall means something systemic.
if (( stored * 10 < pinned_count * 9 )); then
  echo "too many gaps: stored $stored of $pinned_count pinned ids (< 90%)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID"
