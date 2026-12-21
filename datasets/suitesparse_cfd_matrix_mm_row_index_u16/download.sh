#!/usr/bin/env bash
# Download the 84 pinned SuiteSparse Matrix Market tarballs of computational-fluid-dynamics matrices
# (257,384,260 bytes; selection pinned from ssstats.csv 31-Oct-2023 in scripts/cfd_mtx.py), plus the
# SuiteSparse about page and the 22 group pages (license evidence). Each tarball is pinned by exact
# Content-Length and Cloudflare R2 ETag (plain MD5, or MD5-of-8-MiB-part-MD5s with a -N suffix), and must
# contain <Name>/<Name>.mtx with a coordinate banner, the '% name:', '% id:', '% kind:' headers and a
# size line matching the pinned order (<= 65535). Observed SHA-256 values go to SHA256SUMS.observed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_cfd_matrix_mm_row_index_u16"
BASE_URL="${SUITESPARSE_MM_BASE_URL:-https://sparse.tamu.edu/MM}"
SITE_URL="https://sparse.tamu.edu"
ABOUT_URL="$SITE_URL/about"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-suitesparse-cfd/1.0"
TOOL="$RECIPE_DIR/scripts/cfd_mtx.py"
EXPECTED_COUNT=84
EXPECTED_TOTAL=257384260
EXPECTED_GROUPS=22

mkdir -p "$DOWNLOAD_DIR/groups" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$TOOL" selftest

fetch_small() {  # url output max_bytes
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --max-filesize "$3" --user-agent "$UA" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# License evidence 1: the SuiteSparse about page states the matrices are CC-BY 4.0.
fetch_small "$ABOUT_URL" "$DOWNLOAD_DIR/about.html" 2000000
if ! tr -s '[:space:]' ' ' < "$DOWNLOAD_DIR/about.html" \
    | grep -Eiq 'matrices themselves are under the CC-BY 4\.0 Licen[cs]e'; then
  echo "FATAL: about page no longer states the CC-BY 4.0 grant for the matrices" >&2
  exit 1
fi
echo "license_ok CC-BY-4.0 source=$ABOUT_URL"

mapfile -t ENTRIES < <(python3 -I "$TOOL" list)
mapfile -t SS_GROUPS < <(python3 -I "$TOOL" groups)
if [ "${#ENTRIES[@]}" != "$EXPECTED_COUNT" ]; then echo "FATAL: expected $EXPECTED_COUNT pinned tarballs" >&2; exit 1; fi
if [ "${#SS_GROUPS[@]}" != "$EXPECTED_GROUPS" ]; then echo "FATAL: expected $EXPECTED_GROUPS pinned groups" >&2; exit 1; fi

# License evidence 2: every group page lists its pinned matrices and carries no group-level restriction
# (contrast: the blocked Schenk_* groups reproduce a research-only / University of Basel clause).
for g in "${SS_GROUPS[@]}"; do
  page="$DOWNLOAD_DIR/groups/$g.html"
  fetch_small "$SITE_URL/$g?per_page=All" "$page" 5000000
  text="$(tr -s '[:space:]' ' ' < "$page")"
  if grep -Eiq 'research purposes|non-?commercial|not be redistributed|all rights reserved|University of Basel' <<<"$text"; then
    echo "FATAL: group page $g now carries restrictive terms; re-check rights" >&2
    exit 1
  fi
  for entry in "${ENTRIES[@]}"; do
    read -r eg en _file _bytes <<<"$entry"
    if [ "$eg" = "$g" ] && ! grep -Fq "MM/$g/$en.tar.gz" "$page"; then
      echo "FATAL: group page $g no longer lists MM/$g/$en.tar.gz" >&2
      exit 1
    fi
  done
  echo "group_page_ok $g"
done

fetched=0
PINNED_FILES=()
for entry in "${ENTRIES[@]}"; do
  read -r group name file expected_bytes <<<"$entry"
  PINNED_FILES+=("$file")
  out="$DOWNLOAD_DIR/$file"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$expected_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    :
  else
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out.part"; fi
    rm -f "$out"
    echo "downloading $group/$name expected_bytes=$expected_bytes url=$BASE_URL/$group/$name.tar.gz"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --silent --show-error --user-agent "$UA" \
      --output "$out.part" "$BASE_URL/$group/$name.tar.gz" < /dev/null
    got="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$got" != "$expected_bytes" ]; then
      echo "FATAL: $group/$name.tar.gz size $got != pinned $expected_bytes (partial kept for resume if smaller)" >&2
      if [ "$got" -gt "$expected_bytes" ]; then rm -f "$out.part"; fi
      exit 1
    fi
    mv "$out.part" "$out"
    fetched=$((fetched + 1))
  fi
  if ! python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR" --name "$group/$name"; then
    echo "FATAL: $group/$name.tar.gz failed payload validation (size/ETag/member/banner/headers/size line); removing it" >&2
    rm -f "$out"
    exit 1
  fi
done
echo "fetched_now=$fetched cached=$((EXPECTED_COUNT - fetched))"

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
