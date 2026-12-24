#!/usr/bin/env bash
# Fetch the pinned IGS20 ANTEX weekly release igs20_2447.atx.gz (falls back to
# pcv_archive/ once the week is superseded), the ANTEX 1.4 format description
# and the IGS terms of use. The ANTEX file is size- and SHA-256-checked, then
# fully parsed (scripts/antex.py check-downloads), which asserts the ANTEX 1.4
# / PCV TYPE A header and the exact pinned entry and value counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="igs_antex_igs20_receiver_robot_pcv_centimm_i16"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-igs-antex/1.0"

ATX_NAME="igs20_2447.atx.gz"
ATX_URLS=("https://files.igs.org/pub/station/general/$ATX_NAME"
          "https://files.igs.org/pub/station/general/pcv_archive/$ATX_NAME")
ATX_SIZE=7795721
ATX_SHA256="029c63c947218a6239c5006369dfea1d0407f4a6965ee5d3bb2d928a9f0b7e15"
SPEC_URL="https://files.igs.org/pub/station/general/antex14.txt"
TERMS_URL="https://igs.org/wp-content/uploads/2020/09/IGS-Data-and-Product-Disclaimer-and-Terms-of-Use-200805.pdf"
TERMS_SHA256="7b4e253c24073af930c38ac65b30ae5208850c4a5681a0e2c6bbf388e72f8226"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch() {
  # resumable, stall-bounded fetch into .part, then rename
  local url="$1" out="$2"
  curl --globoff --fail --silent --show-error --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# --- license evidence
if [[ ! -s "$DOWNLOAD_DIR/igs_terms_of_use_200805.pdf" ]]; then
  fetch "$TERMS_URL" "$DOWNLOAD_DIR/igs_terms_of_use_200805.pdf"
fi
printf '%s  %s\n' "$TERMS_SHA256" "$DOWNLOAD_DIR/igs_terms_of_use_200805.pdf" | sha256sum --check --status || {
  echo "FATAL: IGS terms PDF SHA-256 mismatch" >&2; exit 1; }
echo "igs_terms_ok sha256=$TERMS_SHA256"

# --- format description (content-checked, not hashed)
if [[ ! -s "$DOWNLOAD_DIR/antex14.txt" ]]; then
  fetch "$SPEC_URL" "$DOWNLOAD_DIR/antex14.txt"
fi
for needle in "ANTEX: The Antenna Exchange Format, Version 1.4" "METH / BY / # / DATE" \
              "ZEN1 / ZEN2 / DZEN" "NOAZI" "F8.1,mF8.2"; do
  grep -qF "$needle" "$DOWNLOAD_DIR/antex14.txt" || {
    echo "FATAL: antex14.txt lacks expected text: $needle" >&2; exit 1; }
done
echo "antex_spec_ok sha256=$(sha256sum "$DOWNLOAD_DIR/antex14.txt" | awk '{print $1}')"

# --- pinned ANTEX weekly release
target="$DOWNLOAD_DIR/$ATX_NAME"
if [[ -s "$target" && "$(stat -c %s "$target")" = "$ATX_SIZE" ]]; then
  echo "atx_present $target"
else
  rm -f "$target"
  ok=0
  for url in "${ATX_URLS[@]}"; do
    # liveness probe: one-byte range GET (the weekly file moves to pcv_archive/)
    if curl --globoff --fail --silent --location --range 0-0 --speed-limit 1 --speed-time 60 \
         --user-agent "$UA" --output /dev/null "$url"; then
      echo "fetching $url"
      if fetch "$url" "$target"; then ok=1; break; fi
    else
      echo "not available: $url"
    fi
  done
  [[ "$ok" = 1 ]] || { echo "FATAL: $ATX_NAME not retrievable from any pinned URL" >&2; exit 1; }
fi
actual="$(stat -c %s "$target")"
[[ "$actual" = "$ATX_SIZE" ]] || { echo "FATAL: $ATX_NAME size $actual != $ATX_SIZE" >&2; exit 1; }
printf '%s  %s\n' "$ATX_SHA256" "$target" | sha256sum --check --status || {
  echo "FATAL: $ATX_NAME SHA-256 mismatch" >&2; exit 1; }
gzip -t "$target" || { echo "FATAL: corrupt gzip $ATX_NAME" >&2; exit 1; }
head1="$( { gzip -dc "$target" 2>/dev/null || true; } | head -n 2)"
grep -qE '^ +1\.4 +M +ANTEX VERSION / SYST' <<<"$head1" || {
  echo "FATAL: first line is not 'ANTEX VERSION / SYST' 1.4 M" >&2; exit 1; }
grep -qE '^A +PCV TYPE / REFANT' <<<"$head1" || {
  echo "FATAL: second line is not 'PCV TYPE / REFANT' A" >&2; exit 1; }
echo "atx_ok bytes=$actual sha256=$ATX_SHA256"

# --- semantic validation: strict parse of every antenna entry + pinned counts
python3 -I "$RECIPE_DIR/scripts/antex.py" check-downloads --atx "$target"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
