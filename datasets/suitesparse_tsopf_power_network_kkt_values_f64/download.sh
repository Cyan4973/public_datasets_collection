#!/usr/bin/env bash
# Download 7 SuiteSparse TSOPF Matrix Market tarballs (297,765,028 bytes total; exactly one matrix
# per base network, FS where available, else RS, the largest contingency rung) plus the SuiteSparse
# about page
# (license evidence). Each tarball is pinned by exact Content-Length
# and Cloudflare R2 ETag (plain MD5, or S3-style MD5-of-8-MiB-part-MD5s with -N suffix), and its
# <name>/<name>.mtx member must carry the expected banner ('symmetric' for FS, 'general' for RS),
# the '% name: TSOPF/<name>' header and the pinned size line. Observed SHA-256 values are
# recorded in SHA256SUMS.observed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_tsopf_power_network_kkt_values_f64"
BASE_URL="${TSOPF_BASE_URL:-https://sparse.tamu.edu/MM/TSOPF}"
ABOUT_URL="https://sparse.tamu.edu/about"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-suitesparse-tsopf/1.0"
TOOL="$RECIPE_DIR/scripts/tsopf_mtx.py"
EXPECTED_COUNT=7

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$TOOL" selftest

# License evidence: the SuiteSparse about page states the matrices are CC-BY 4.0.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 120 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/about.html.part" "$ABOUT_URL"
mv "$DOWNLOAD_DIR/about.html.part" "$DOWNLOAD_DIR/about.html"
if ! tr -s '[:space:]' ' ' < "$DOWNLOAD_DIR/about.html" \
    | grep -Eiq 'matrices themselves are under the CC-BY 4\.0 Licen[cs]e'; then
  echo "FATAL: about page no longer states the CC-BY 4.0 grant for the matrices" >&2
  exit 1
fi
echo "license_ok CC-BY-4.0 source=$ABOUT_URL"

mapfile -t ENTRIES < <(python3 -I "$TOOL" list)
if [ "${#ENTRIES[@]}" != "$EXPECTED_COUNT" ]; then echo "FATAL: expected $EXPECTED_COUNT pinned matrices" >&2; exit 1; fi
for entry in "${ENTRIES[@]}"; do
  name="${entry%% *}"
  expected_bytes="${entry##* }"
  out="$DOWNLOAD_DIR/$name.tar.gz"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$expected_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit name=$name bytes=$expected_bytes"
  else
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out" "$out.part"; fi
    rm -f "$out"
    echo "downloading name=$name expected_bytes=$expected_bytes url=$BASE_URL/$name.tar.gz"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --silent --show-error --user-agent "$UA" \
      --output "$out.part" "$BASE_URL/$name.tar.gz" < /dev/null
    got="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$got" != "$expected_bytes" ]; then
      echo "FATAL: $name.tar.gz size $got != pinned $expected_bytes (partial kept for resume if smaller)" >&2
      if [ "$got" -gt "$expected_bytes" ]; then rm -f "$out.part"; fi
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  if ! python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR" --name "$name"; then
    echo "FATAL: $name.tar.gz failed payload validation; removing it" >&2
    rm -f "$out"
    exit 1
  fi
done

# Tarballs of matrices no longer pinned (smaller contingency rungs, and RS matrices of networks
# that have an FS matrix, dropped as near-duplicates) may remain from earlier runs of this script; remove them so the download dir holds exactly the
# declared resources.
PINNED_FILES=()
for entry in "${ENTRIES[@]}"; do PINNED_FILES+=("${entry%% *}.tar.gz"); done
for f in "$DOWNLOAD_DIR"/TSOPF_*.tar.gz "$DOWNLOAD_DIR"/TSOPF_*.tar.gz.part; do
  [ -e "$f" ] || continue
  base="$(basename "$f")"
  keep=0
  for p in "${PINNED_FILES[@]}"; do
    if [ "$base" = "$p" ]; then keep=1; break; fi
  done
  if [ "$keep" = 0 ]; then echo "removing_unpinned $base"; rm -f "$f"; fi
done

( cd "$DOWNLOAD_DIR" && sha256sum "${PINNED_FILES[@]}" > SHA256SUMS.observed )
cat "$DOWNLOAD_DIR/SHA256SUMS.observed"
count="$(grep -c '\.tar\.gz$' "$DOWNLOAD_DIR/SHA256SUMS.observed")"
if [ "$count" != "$EXPECTED_COUNT" ]; then
  echo "FATAL: expected $EXPECTED_COUNT tarballs, found $count" >&2
  exit 1
fi
total="$(cd "$DOWNLOAD_DIR" && cat "${PINNED_FILES[@]}" | wc -c | tr -d ' ')"
if [ "$total" != "297765028" ]; then
  echo "FATAL: total tarball bytes $total != pinned 297765028" >&2
  exit 1
fi
echo "download_ok tarballs=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
