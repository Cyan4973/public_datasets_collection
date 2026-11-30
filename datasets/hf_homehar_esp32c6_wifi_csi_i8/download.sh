#!/usr/bin/env bash
# Download the 28 pinned Home HAR ESP32-C6 CSI recordings (CSV, Git LFS) from
# the Hugging Face dataset gadgadgad/HomeHAR at a fixed git revision.
# Every CSV is checked against its pinned LFS size and SHA-256 (sources.tsv)
# and its exact CSV header before it is accepted.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="hf_homehar_esp32c6_wifi_csi_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
REVISION="a3de82d9ba251c7113c8c48d308c043d399ecaf6"
BASE_URL="https://huggingface.co/datasets/gadgadgad/HomeHAR/resolve/$REVISION"
README_SHA256="c519f18bcf6d3e08da867dc2ab5112034fc28b84c7ece42b0347311504f1d7fa"
METADATA_SHA256="08def853dccaee98a74a199c8bd446788940441a873793e5fe00bdabc3834326"
EXPECTED_HEADER="type,seq,mac,rssi,rate,noise_floor,fft_gain,agc_gain,channel,local_timestamp,sig_len,rx_state,len,first_word,data"
UA="openzl-public-datasets-homehar-csi/1.0"

DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

# Liveness: one-byte range GET (follows the LFS redirect).
curl -fsSL --max-time 120 --retry 5 --retry-delay 5 -r 0-0 -A "$UA" \
  -o /dev/null "$BASE_URL/data1/drink.csv"
echo "liveness=ok"

fetch_small() {
  local rel="$1" expected_sha="$2" out="$DOWNLOAD_DIR/$1"
  if [ ! -s "$out" ] || ! printf '%s  %s\n' "$expected_sha" "$out" | sha256sum --check --status; then
    rm -f "$out.part"
    curl -fsSL --max-time 180 --retry 5 --retry-delay 5 --retry-all-errors \
      -A "$UA" -o "$out.part" "$BASE_URL/$rel"
    mv "$out.part" "$out"
  fi
  printf '%s  %s\n' "$expected_sha" "$out" | sha256sum --check --status || {
    echo "FATAL: sha256 mismatch for $rel" >&2; exit 1; }
  echo "ok small=$rel sha256=$expected_sha"
}

fetch_small README.md "$README_SHA256"
fetch_small dataset_metadata.json "$METADATA_SHA256"

# The pinned dataset card must still carry the CC BY 4.0 grant.
grep -q '^license: cc-by-4.0$' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README YAML lacks license: cc-by-4.0" >&2; exit 1; }
grep -q 'released under the \[CC BY 4.0\]' "$DOWNLOAD_DIR/README.md" || { echo "FATAL: README lacks CC BY 4.0 license section" >&2; exit 1; }
echo "license=CC-BY-4.0 (README YAML header and License section)"

n_ok=0
total=0
while IFS=$'\t' read -r rel size sha session label split; do
  [ "$rel" = "path" ] && continue
  out="$DOWNLOAD_DIR/$rel"
  mkdir -p "$(dirname "$out")"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit path=$rel bytes=$size"
  else
    rm -f "$out"
    [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out.part"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      echo "discarding oversized partial $out.part"; rm -f "$out.part"
    fi
    echo "downloading path=$rel expected_bytes=$size"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -sS -A "$UA" \
      -o "$out.part" "$BASE_URL/$rel"
    got="$(stat -c %s "$out.part")"
    if [ "$got" != "$size" ]; then
      echo "FATAL: size mismatch for $rel expected=$size got=$got" >&2; exit 1
    fi
    if ! printf '%s  %s\n' "$sha" "$out.part" | sha256sum --check --status; then
      echo "FATAL: sha256 mismatch for $rel (removing partial)" >&2; rm -f "$out.part"; exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "FATAL: sha256 mismatch for cached $rel" >&2; exit 1
  fi
  header="$(sed -n '1{p;q}' "$out" | tr -d '\r')"
  if [ "$header" != "$EXPECTED_HEADER" ]; then
    echo "FATAL: unexpected CSV header in $rel: $header" >&2; exit 1
  fi
  first_row="$(sed -n '2{p;q}' "$out")"
  case "$first_row" in
    CSI_DATA,*) ;;
    *) echo "FATAL: first data row of $rel is not CSI_DATA" >&2; exit 1 ;;
  esac
  n_ok=$((n_ok + 1))
  total=$((total + size))
  echo "ok path=$rel bytes=$size sha256=$sha session=$session label=$label"
done < "$RECIPE_DIR/sources.tsv"

if [ "$n_ok" != "28" ]; then
  echo "FATAL: expected 28 recordings, validated $n_ok" >&2; exit 1
fi
echo "validated_recordings=$n_ok csv_bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
