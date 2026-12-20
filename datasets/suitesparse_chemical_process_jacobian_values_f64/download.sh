#!/usr/bin/env bash
# Download the 25 pinned SuiteSparse Matrix Market tarballs of kind 'chemical process simulation
# problem[ sequence]' from the Grund, Zitney and VanVelzen groups (111,878,711 bytes), plus
# the SuiteSparse about page and the three group pages (license evidence). Each tarball is pinned by
# exact Content-Length and Cloudflare R2 ETag (plain MD5, or S3-style MD5-of-8-MiB-part-MD5s with a -N
# suffix), its member list must match (sequence tarballs: exactly the pinned A_<kk> members), and its
# top-level <name>/<name>.mtx must carry the 'coordinate real general' banner, the '% name:', '% id:'
# and '% kind:' headers and the pinned size line. Observed SHA-256 values go to SHA256SUMS.observed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="suitesparse_chemical_process_jacobian_values_f64"
BASE_URL="${SUITESPARSE_MM_BASE_URL:-https://sparse.tamu.edu/MM}"
ABOUT_URL="https://sparse.tamu.edu/about"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-suitesparse-chemprocess/1.0"
TOOL="$RECIPE_DIR/scripts/chem_mtx.py"
EXPECTED_COUNT=25
EXPECTED_TOTAL=111878711

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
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

# License evidence 2: each group page carries its technical description and no group-level
# restriction (contrast: the blocked Schenk_* groups reproduce a research-only clause).
check_group() {  # group expected_description_regex
  local group="$1" pattern="$2" out="$DOWNLOAD_DIR/group_$1.html" text
  fetch_small "https://sparse.tamu.edu/$group?per_page=All" "$out" 5000000
  text="$(tr -s '[:space:]' ' ' < "$out")"
  if ! grep -Eiq "$pattern" <<<"$text"; then
    echo "FATAL: $group group page no longer carries the expected description ($pattern)" >&2
    exit 1
  fi
  if grep -Eiq 'research purposes|non-?commercial|not be redistributed|all rights reserved' <<<"$text"; then
    echo "FATAL: $group group page now carries restrictive terms; re-check rights" >&2
    exit 1
  fi
  echo "group_page_ok $group no group-level restriction"
}
check_group Grund 'Matrices from Friedrich Grund, WIAS Berlin'
check_group Zitney 'Chemical engineering applications\. S\. Zitney, Cray Research'
check_group VanVelzen 'Chemical process simulation matrices from Nils van Velzen'

mapfile -t ENTRIES < <(python3 -I "$TOOL" list)
if [ "${#ENTRIES[@]}" != "$EXPECTED_COUNT" ]; then echo "FATAL: expected $EXPECTED_COUNT pinned tarballs" >&2; exit 1; fi
fetched=0
PINNED_FILES=()
for entry in "${ENTRIES[@]}"; do
  read -r label file expected_bytes <<<"$entry"
  PINNED_FILES+=("$file")
  out="$DOWNLOAD_DIR/$file"
  if [ -f "$out" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$expected_bytes" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    :
  else
    if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$out.part"; fi
    rm -f "$out"
    echo "downloading $label expected_bytes=$expected_bytes url=$BASE_URL/$label.tar.gz"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --silent --show-error --user-agent "$UA" \
      --output "$out.part" "$BASE_URL/$label.tar.gz" < /dev/null
    got="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$got" != "$expected_bytes" ]; then
      echo "FATAL: $label.tar.gz size $got != pinned $expected_bytes (partial kept for resume if smaller)" >&2
      if [ "$got" -gt "$expected_bytes" ]; then rm -f "$out.part"; fi
      exit 1
    fi
    mv "$out.part" "$out"
    fetched=$((fetched + 1))
  fi
  if ! python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR" --name "$label" > /dev/null; then
    echo "FATAL: $label.tar.gz failed payload validation (size/ETag/members/banner/headers/size line); removing it" >&2
    rm -f "$out"
    exit 1
  fi
done
echo "fetched_now=$fetched cached=$((EXPECTED_COUNT - fetched))"

# Re-run the full validation once over the whole set.
python3 -I "$TOOL" check-download --downloads "$DOWNLOAD_DIR"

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
