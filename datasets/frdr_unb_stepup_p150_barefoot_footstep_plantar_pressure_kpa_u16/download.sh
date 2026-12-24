#!/usr/bin/env bash
# Fetch the pinned StepUP-P150 (FRDR doi:10.20383/103.01285) resources:
#   - submitted_data/README.txt (license + layout; pinned size and SHA-256)
#   - py/<pid>/BF/W1/metadata.csv for 30 participants (pinned size and SHA-256)
#   - py/<pid>/BF/W1/trial.npz    for the same 30 participants (pinned size,
#     ZIP member CRC-32, inflated size, deflate size, frame count and SHA-256;
#     a pin reset to '-' falls back to recording the SHA-256 on first download
#     in trial_sha256.observed.tsv and checking it on later runs)
# from the anonymous FRDR Globus HTTPS collection. Participants are
# 001, 006, 011, ..., 146 (every 5th of 150). Every trial.npz is structurally
# validated after download by a full raw-deflate inflate of its single member
# arr_0.npy (ZIP64 layout, CRC-32, NPY header '<u2' (T,720,240), C order).
# Nothing else is fetched: no pipeline_1/2.npz, no .mat copies, no other
# footwear/speed trials, and no participant_metadata.csv (demographics).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="frdr_unb_stepup_p150_barefoot_footstep_plantar_pressure_kpa_u16"
BASE_URL="${STEPUP_BASE_URL:-https://g-772fa5.cd4fe.0ec8.data.globus.org/1/published/publication_1280/submitted_data}"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-stepup-p150/1.0"
MAX_ATTEMPTS="${STEPUP_MAX_ATTEMPTS:-5}"
PY="$RECIPE_DIR/scripts/stepup.py"
OBSERVED="$DOWNLOAD_DIR/trial_sha256.observed.tsv"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

sha_ok() { printf '%s  %s\n' "$1" "$2" | sha256sum --check --status; }

code="$(curl --silent --location --range 0-0 --max-time 60 --user-agent "$UA" \
  --output /dev/null --write-out '%{http_code}' "$BASE_URL/README.txt" || true)"
echo "liveness url=$BASE_URL/README.txt http=$code"
case "$code" in 200|206) ;; *) echo "FATAL: liveness check failed (http=$code)" >&2; exit 1 ;; esac

touch "$OBSERVED"

validate() {
  # validate <rel> <path> <kind>
  local rel="$1" path="$2" kind="$3"
  case "$kind" in
    trial) python3 -I "$PY" check-trial --rel "$rel" --path "$path" ;;
    meta) python3 -I "$PY" check-metadata --rel "$rel" --path "$path" ;;
    readme) grep -q 'CC BY 4.0 license' "$path" && grep -q 'StepUP-P150' "$path" ;;
  esac
}

fetch_file() {
  # fetch_file <rel> <size> <sha256 or -> <kind>
  local rel="$1" size="$2" sha="$3" kind="$4"
  local out="$DOWNLOAD_DIR/$rel" part="$DOWNLOAD_DIR/$rel.part"
  mkdir -p "$(dirname "$out")"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    if [ "$sha" != "-" ] && sha_ok "$sha" "$out"; then echo "cache_hit file=$rel"; return 0; fi
    if [ "$sha" = "-" ]; then
      local seen; seen="$(awk -v r="$rel" '$1==r{print $2}' "$OBSERVED" | tail -1)"
      if [ -n "$seen" ] && sha_ok "$seen" "$out"; then echo "cache_hit file=$rel (observed sha256)"; return 0; fi
    fi
  fi
  rm -f "$out"
  local attempt=0 have rc
  while :; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt "$MAX_ATTEMPTS" ]; then echo "FATAL: $rel not obtained after $MAX_ATTEMPTS attempts" >&2; exit 1; fi
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then echo "discard oversized partial file=$rel have=$have"; rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      rc=0
      curl --fail --silent --show-error --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 1))" \
        --user-agent "$UA" --output "$part" "$BASE_URL/$rel" || rc=$?
      if [ "$rc" != "0" ]; then echo "curl_exit=$rc file=$rel attempt=$attempt (will resume)"; sleep 5; continue; fi
    fi
    have="$(stat -c %s "$part")"
    if [ "$have" != "$size" ]; then echo "size_mismatch file=$rel have=$have expected=$size (will resume)"; continue; fi
    if [ "$sha" != "-" ] && ! sha_ok "$sha" "$part"; then
      echo "sha256_mismatch file=$rel attempt=$attempt; discarding"; rm -f "$part"; continue
    fi
    if ! validate "$rel" "$part" "$kind"; then
      echo "semantic_validation_failed file=$rel attempt=$attempt; discarding"; rm -f "$part"; continue
    fi
    if [ "$sha" = "-" ] && [ "$kind" = "trial" ]; then
      local got seen
      got="$(sha256sum "$part" | cut -d' ' -f1)"
      seen="$(awk -v r="$rel" '$1==r{print $2}' "$OBSERVED" | tail -1)"
      if [ -n "$seen" ] && [ "$seen" != "$got" ]; then
        echo "FATAL: $rel sha256 $got differs from previously observed $seen (upstream changed?)" >&2; exit 1
      fi
      [ -n "$seen" ] || printf '%s\t%s\n' "$rel" "$got" >> "$OBSERVED"
    fi
    mv "$part" "$out"
    echo "fetched file=$rel bytes=$size"
    return 0
  done
}

mapfile -t RESOURCES < <(python3 -I "$PY" resources)
[ "${#RESOURCES[@]}" = "61" ] || { echo "FATAL: expected 61 pinned resources, got ${#RESOURCES[@]}" >&2; exit 1; }
total=0
for line in "${RESOURCES[@]}"; do read -r rel size sha kind <<< "$line"; total=$((total + size)); done
[ "$total" = "189789451" ] || { echo "FATAL: pinned byte total $total != 189789451" >&2; exit 1; }
echo "pinned_scope_ok resources=${#RESOURCES[@]} bytes=$total"

n=0
for line in "${RESOURCES[@]}"; do
  read -r rel size sha kind <<< "$line"
  case "$rel" in README.txt) k=readme ;; *metadata.csv) k=meta ;; *trial.npz) k=trial ;; *) echo "FATAL: unknown resource $rel" >&2; exit 1 ;; esac
  fetch_file "$rel" "$size" "$sha" "$k"
  n=$((n + 1))
  if [ $((n % 10)) = 0 ]; then echo "[$(date -Is)] progress resources=$n/${#RESOURCES[@]}"; fi
done

obs="$(wc -l < "$OBSERVED")"
echo "observed_trial_sha256_rows=$obs (only used for trials whose sha256 pin is '-'; all 30 are pinned)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
