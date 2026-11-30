#!/usr/bin/env bash
# Download the pinned Google Workload Traces v2 bravo.a thread zips (sources.tsv)
# plus the bucket README/LICENSE/CHANGELOG, verifying size, MD5 and trace structure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_workload_traces_v2_data_addresses_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
TRACE_DIR="$DOWNLOAD_DIR/trace"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET_URL="https://storage.googleapis.com/external-traces-v2"
UA="openzl-public-datasets-google-workload-traces/1.0"

mkdir -p "$TRACE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Bucket documents, pinned by size and MD5 (GCS md5Hash, generation 2025-04-05).
fetch_doc() {
  local name="$1" size="$2" md5="$3" target="$DOWNLOAD_DIR/$1"
  if [[ ! -s "$target" ]] || ! printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
      --max-time 120 --max-filesize 100000 --user-agent "$UA" \
      --output "$target.part" "$BUCKET_URL/$name"
    mv "$target.part" "$target"
  fi
  [[ "$(stat -c %s "$target")" = "$size" ]] || { echo "FATAL: $name size changed" >&2; exit 1; }
  printf '%s  %s\n' "$md5" "$target" | md5sum --check --status \
    || { echo "FATAL: $name MD5 changed" >&2; exit 1; }
  echo "doc_ok name=$name bytes=$size md5=$md5"
}
fetch_doc LICENSE.txt 1477 ed95029407f28130a515dc4cf5cc9d28
fetch_doc README.txt 9506 f526b1848dd6e45ee6e986d749540077
fetch_doc CHANGELOG.txt 571 112ce42e003f9f552e5c989b85449cdd
grep -q "Copyright (c) 2025 Google LLC." "$DOWNLOAD_DIR/LICENSE.txt"
grep -q "Redistribution and use in source and binary forms" "$DOWNLOAD_DIR/LICENSE.txt"
grep -q "captured using DynamoRIO's drmemtrace" "$DOWNLOAD_DIR/README.txt"

count=0
total=0
while IFS=$'\t' read -r thread_id object_name size_bytes md5; do
  [[ "$thread_id" != "thread_id" ]] || continue
  target="$TRACE_DIR/$(basename "$object_name")"
  if [[ -s "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]] \
    && printf '%s  %s\n' "$md5" "$target" | md5sum --check --status; then
    echo "cache_hit tid=$thread_id bytes=$size_bytes"
  else
    rm -f "$target"
    if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") > size_bytes )); then
      rm -f "$target.part"
    fi
    if [[ ! -s "$target.part" ]] || [[ "$(stat -c %s "$target.part")" != "$size_bytes" ]]; then
      echo "fetch tid=$thread_id bytes=$size_bytes"
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize "$((size_bytes + 1024))" --user-agent "$UA" \
        --output "$target.part" "$BUCKET_URL/$object_name"
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL: size mismatch tid=$thread_id expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    if ! printf '%s  %s\n' "$md5" "$target.part" | md5sum --check --status; then
      rm -f "$target.part"
      echo "FATAL: MD5 mismatch tid=$thread_id (partial removed; re-run to refetch)" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  # Semantic check: chunk.NNNN members contiguous, CRCs good, 12-byte records,
  # HEADER/THREAD(tid)/PID at the head and FOOTER at the end.
  python3 -I "$RECIPE_DIR/scripts/gwt_trace.py" validate --zip "$target" --thread-id "$thread_id"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" = 60 ]] || { echo "FATAL: expected 60 threads, got $count" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID threads=$count bytes=$total"
