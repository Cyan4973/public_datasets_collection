#!/usr/bin/env bash
# Download all 192 SuiteSparse Sandia-group Matrix Market tarballs (74,176,566 bytes; Xyce circuit
# simulation Jacobians by R. Hoekstra) plus the SuiteSparse about page and the Sandia group page
# (license evidence). Each tarball is pinned by exact Content-Length and Cloudflare R2 ETag (plain
# MD5, or S3-style MD5-of-8-MiB-part-MD5s with -N suffix), and its <name>/<name>.mtx member must carry
# the 'coordinate real general' banner, the '% name: Sandia/<name>' and '% author: R. Hoekstra'
# headers and the pinned size line. Observed SHA-256 values are recorded in SHA256SUMS.observed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_sandia_xyce_circuit_jacobian_values_f64"
BASE_URL="${SANDIA_BASE_URL:-https://sparse.tamu.edu/MM/Sandia}"
ABOUT_URL="https://sparse.tamu.edu/about"
GROUP_URL="https://sparse.tamu.edu/Sandia?per_page=All"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-suitesparse-sandia/1.0"
TOOL="$RECIPE_DIR/scripts/sandia_mtx.py"
EXPECTED_COUNT=192
EXPECTED_TOTAL=74176566

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$TOOL" selftest

# License evidence 1: the SuiteSparse about page states the matrices are CC-BY 4.0.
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

# License evidence 2: the Sandia group page carries only a technical description and no
# group-level restriction (contrast: the blocked Schenk_* groups reproduce a research-only clause).
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/sandia_group.html.part" "$GROUP_URL"
mv "$DOWNLOAD_DIR/sandia_group.html.part" "$DOWNLOAD_DIR/sandia_group.html"
GROUP_TEXT="$(tr -s '[:space:]' ' ' < "$DOWNLOAD_DIR/sandia_group.html")"
if ! grep -Eiq 'Circuit simulation matrices from Sandia National Laborator' <<<"$GROUP_TEXT"; then
  echo "FATAL: Sandia group page no longer carries the expected group description" >&2
  exit 1
fi
if grep -Eiq 'research purposes|non-?commercial|not be redistributed|all rights reserved' <<<"$GROUP_TEXT"; then
  echo "FATAL: Sandia group page now carries restrictive terms; re-check rights" >&2
  exit 1
fi
echo "group_page_ok no group-level restriction source=$GROUP_URL"

mapfile -t ENTRIES < <(python3 -I "$TOOL" list)
if [ "${#ENTRIES[@]}" != "$EXPECTED_COUNT" ]; then echo "FATAL: expected $EXPECTED_COUNT pinned matrices" >&2; exit 1; fi
fetched=0
for entry in "${ENTRIES[@]}"; do
  name="${entry%% *}"
  expected_bytes="${entry##* }"
  out="$DOWNLOAD_DIR/$name.tar.gz"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$expected_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    :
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
    fetched=$((fetched + 1))
  fi
  if ! python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR" --name "$name" > /dev/null; then
    echo "FATAL: $name.tar.gz failed payload validation (size/ETag/banner/header/size line); removing it" >&2
    rm -f "$out"
    exit 1
  fi
done
echo "fetched_now=$fetched cached=$((EXPECTED_COUNT - fetched))"

# Re-run the full validation once over the whole set.
python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR"

PINNED_FILES=()
for entry in "${ENTRIES[@]}"; do PINNED_FILES+=("${entry%% *}.tar.gz"); done
( cd "$DOWNLOAD_DIR" && sha256sum "${PINNED_FILES[@]}" > SHA256SUMS.observed )
count="$(grep -c '\.tar\.gz$' "$DOWNLOAD_DIR/SHA256SUMS.observed")"
if [ "$count" != "$EXPECTED_COUNT" ]; then
  echo "FATAL: expected $EXPECTED_COUNT tarballs, found $count" >&2
  exit 1
fi
total="$(cd "$DOWNLOAD_DIR" && cat "${PINNED_FILES[@]}" | wc -c | tr -d ' ')"
if [ "$total" != "$EXPECTED_TOTAL" ]; then
  echo "FATAL: total tarball bytes $total != pinned $EXPECTED_TOTAL" >&2
  exit 1
fi
echo "download_ok tarballs=$count bytes=$total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
