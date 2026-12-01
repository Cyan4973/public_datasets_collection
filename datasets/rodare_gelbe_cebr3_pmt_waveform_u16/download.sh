#!/usr/bin/env bash
# Download bounded leading prefixes of 29 pinned RODARE 2807 runs.
#
# IMPORTANT: rodare.hzdr.de answers "accept-ranges: none" and ignores Range;
# every run is a 9-10 GB tar.gz. Each fetch is therefore a bounded stream,
#   curl URL | head -c PREFIX_BYTES > part
# (curl stops on the closed pipe). Never "curl -o" a run URL, never "-C -".
# Every attempt, including retries, is bounded by head -c; retries are capped.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="rodare_gelbe_cebr3_pmt_waveform_u16"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
DL="$DATA_ABS/downloads/$DATASET_ID"
PREFIX_DIR="$DL/prefixes"
mkdir -p "$LOG_DIR" "$PREFIX_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

PY=(python3 -I "$RECIPE_DIR/scripts/rodare_cebr3.py")
RUNS="$RECIPE_DIR/runs.tsv"
PREFIX_BYTES=6291456      # must equal PREFIX_BYTES in scripts/rodare_cebr3.py
MAX_ATTEMPTS=3
API="https://rodare.hzdr.de/api/records/2807"
BUCKET="https://rodare.hzdr.de/api/files/843325d3-377a-44e5-97b5-5e0be0974e1f"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

# 1. Record metadata (small JSON): license, DOI, pinned file sizes and md5.
curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" "$API" -o "$DL/record_2807.json.part"
mv "$DL/record_2807.json.part" "$DL/record_2807.json"
"${PY[@]}" check-record --record "$DL/record_2807.json" --runs "$RUNS"

# 2. Data_table.xlsx (56 KB): per-measurement settings used for the selection.
XLSX="$DL/Data_table.xlsx"
if [ ! -s "$XLSX" ] || [ "$(sha256sum "$XLSX" | cut -d' ' -f1)" != "c2fe7229d0c89082e0b61396634c37152586ae6874abad20981432f21efc6f90" ]; then
  curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" "$BUCKET/Data_table.xlsx" -o "$XLSX.part"
  mv "$XLSX.part" "$XLSX"
fi
"${PY[@]}" check-select --xlsx "$XLSX" --runs "$RUNS"

# 3. Bounded prefixes. prefix_sha256.tsv records the full-prefix SHA-256 on
#    first fetch; a later fetch with a different hash fails loudly.
PINS="$DL/prefix_sha256.tsv"
touch "$PINS"
ok=0
while IFS=$'\t' read -r run tar_size md5 paddle gate source baseline pin1; do
  case "$run" in ""|\#*) continue ;; esac
  out="$PREFIX_DIR/$run.tar.gz.prefix"
  url="$BUCKET/${run/+/%2B}.tar.gz"
  prior="$(awk -F'\t' -v r="$run" '$1==r {print $2}' "$PINS" | tail -1)"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if full="$("${PY[@]}" check-prefix --prefix "$out" --run "$run" --pin "$pin1")"; then
      if [ -n "$prior" ] && [ "$prior" != "$full" ]; then
        echo "FATAL: cached prefix of $run changed: $full != recorded $prior"; exit 1
      fi
      [ -n "$prior" ] || printf '%s\t%s\n' "$run" "$full" >> "$PINS"
      echo "cache_hit run=$run sha256=$full"
      ok=$((ok + 1)); continue
    fi
    echo "  cached prefix of $run invalid; refetching"
  fi
  got=""
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    rm -f "$out.part"
    # Bounded stream: head -c closes the pipe after PREFIX_BYTES; curl then
    # exits with a write error (23), which is expected. pipefail is lifted
    # for this pipeline only; the byte count decides success.
    set +o pipefail
    curl -sL --speed-limit 1024 --speed-time 60 --max-time 900 -A "$UA" "$url" \
      | head -c "$PREFIX_BYTES" > "$out.part"
    rc="${PIPESTATUS[0]}"
    set -o pipefail
    sz="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$sz" != "$PREFIX_BYTES" ]; then
      echo "  WARN: $run attempt $attempt short prefix ($sz bytes, curl rc=$rc)"; sleep 10; continue
    fi
    if full="$("${PY[@]}" check-prefix --prefix "$out.part" --run "$run" --pin "$pin1")"; then
      got="$full"; break
    fi
    echo "FATAL: $run prefix is semantically invalid (see message above)"; rm -f "$out.part"; exit 1
  done
  if [ -z "$got" ]; then
    echo "FATAL: $run: no complete $PREFIX_BYTES-byte prefix after $MAX_ATTEMPTS attempts"; rm -f "$out.part"; exit 1
  fi
  if [ -n "$prior" ] && [ "$prior" != "$got" ]; then
    echo "FATAL: prefix of $run changed upstream: $got != recorded $prior"; rm -f "$out.part"; exit 1
  fi
  mv "$out.part" "$out"
  [ -n "$prior" ] || printf '%s\t%s\n' "$run" "$got" >> "$PINS"
  echo "downloaded run=$run bytes=$PREFIX_BYTES sha256=$got"
  ok=$((ok + 1))
done < "$RUNS"

expected="$(grep -vc '^#' "$RUNS")"
if [ "$ok" != "$expected" ]; then
  echo "FATAL: only $ok of $expected prefixes valid"; exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID prefixes=$ok bytes=$((ok * PREFIX_BYTES))"
