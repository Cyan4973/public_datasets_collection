#!/usr/bin/env bash
# Fetch the dataset card and data dictionary (license and schema evidence) and
# the 40 kept runs/<run>/phases.parquet files of
# huggingface.co/datasets/jacobmorrison/olmo-training-power-telemetry at the
# pinned revision; validate size, LFS sha256, license text and Parquet
# structure (schema, row counts, start_mono_ns footer statistics).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_olmo_power_telemetry_phase_start_mono_ns_i64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/pins.tsv"

HF_REPO="https://huggingface.co/datasets/jacobmorrison/olmo-training-power-telemetry"
HF_REV="2059a97dfd04d855797ea50be0387cc35021c947"
README_BYTES=27426
README_SHA256="5ce9d2921cdc56d05f605bb90a43496bf15eebf4a89cf89d505f760ec89e5289"
DICT_BYTES=18667
DICT_SHA256="ff5bf2086b35f564a010c7118e91950f82ff85258ac72e9a927d1d0df125e134"
UA="openzl-public-datasets-olmo-phases/1.0"

mkdir -p "$DOWNLOAD_DIR/runs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$HF_REV"

python3 -I -B "$RECIPE_DIR/scripts/selftest_olmopq.py" < /dev/null

small_get() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

check_pinned() {  # file bytes sha256 label
  [[ "$(stat -c %s "$1")" == "$2" ]] || { echo "FATAL: $4 size $(stat -c %s "$1") != $2" >&2; exit 1; }
  printf '%s  %s\n' "$3" "$1" | sha256sum --check --status \
    || { echo "FATAL: $4 sha256 mismatch" >&2; exit 1; }
}

# 1. Dataset card (license evidence) and data dictionary (schema evidence).
readme="$DOWNLOAD_DIR/README.md"
small_get "$HF_REPO/resolve/$HF_REV/README.md" "$readme" 200000
check_pinned "$readme" "$README_BYTES" "$README_SHA256" "README.md"
grep -q '^license: odc-by$' "$readme" || { echo "FATAL: README lacks 'license: odc-by'" >&2; exit 1; }
grep -q 'data_files: runs/\*/phases.parquet' "$readme" || { echo "FATAL: README lacks the phases config" >&2; exit 1; }
echo "readme_ok bytes=$README_BYTES sha256=$README_SHA256 license=odc-by"

dict="$DOWNLOAD_DIR/DATA_DICTIONARY.md"
small_get "$HF_REPO/resolve/$HF_REV/DATA_DICTIONARY.md" "$dict" 200000
check_pinned "$dict" "$DICT_BYTES" "$DICT_SHA256" "DATA_DICTIONARY.md"
grep -q 'CLOCK_MONOTONIC' "$dict" || { echo "FATAL: data dictionary lacks the CLOCK_MONOTONIC definition" >&2; exit 1; }
grep -q '`start_mono_ns`, `end_mono_ns`' "$dict" || { echo "FATAL: data dictionary lacks the phases column list" >&2; exit 1; }
echo "data_dictionary_ok bytes=$DICT_BYTES sha256=$DICT_SHA256"

# 2. phases.parquet files: resumable, stall-bounded transfers into .part, then rename.
fetch_big() {  # run size sha256
  local run="$1" size="$2" sha="$3"
  local out="$DOWNLOAD_DIR/runs/$run/phases.parquet" url="$HF_REPO/resolve/$HF_REV/runs/$run/phases.parquet"
  mkdir -p "$DOWNLOAD_DIR/runs/$run"
  if [[ "${FORCE_DOWNLOAD:-0}" == "1" ]]; then rm -f "$out" "$out.part"; fi
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" ]]; then
    echo "cache_hit $run"
  else
    rm -f "$out"
    local attempt=0 have
    while :; do
      have=0
      [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
      if (( have > size )); then
        echo "partial $run larger than expected ($have > $size); restarting"
        rm -f "$out.part"; have=0
      fi
      (( have == size )) && break
      attempt=$((attempt + 1))
      if (( attempt > 8 )); then
        echo "FATAL: giving up on $run after $((attempt - 1)) attempts at $have/$size bytes" >&2
        exit 1
      fi
      echo "[$(date -Is)] curl $run attempt=$attempt resume_from=$have expected=$size"
      curl --fail --location --continue-at - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
        --no-progress-meter --user-agent "$UA" \
        --output "$out.part" "$url" < /dev/null \
        || echo "curl exit=$? for $run at $(stat -c %s "$out.part" 2>/dev/null || echo 0) bytes; resuming"
    done
    mv "$out.part" "$out"
  fi
  if ! printf '%s  %s\n' "$sha" "$out" | sha256sum --check --status; then
    echo "FATAL: $run phases.parquet sha256 mismatch; removing corrupt file" >&2
    rm -f "$out"
    exit 1
  fi
  echo "file_ok $run bytes=$size sha256=$sha"
}

n=0
total=0
while IFS=$'\t' read -r run decision size sha rest; do
  [[ "$run" == "run" || -z "$run" ]] && continue
  [[ "$decision" == "keep" ]] || { echo "skip $run ($decision)"; continue; }
  fetch_big "$run" "$size" "$sha"
  # Semantic validation: exact schema, writer, INT64 rank/start_mono_ns, zero
  # nulls, pinned num_rows/row groups and start_mono_ns footer statistics.
  python3 -I -B "$RECIPE_DIR/scripts/olmo_phases.py" preflight \
    --file "$DOWNLOAD_DIR/runs/$run/phases.parquet" --run "$run" --pins "$PINS" < /dev/null
  n=$((n + 1))
  total=$((total + size))
done < "$PINS"

[[ "$n" == 40 ]] || { echo "FATAL: expected 40 kept runs, fetched $n" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID runs=$n parquet_bytes=$total"
