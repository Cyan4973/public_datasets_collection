#!/usr/bin/env bash
# Fetch the 50 Cremona allcurves conductor-range tables (conductors 0-499,999)
# from JohnCremona/ecdata pinned to commit 6fedd3ab, plus the pinned README and
# LICENSE that carry the Artistic-2.0 data grant. Every file is checked for exact
# size and git blob SHA-1 (from the pinned commit tree) and every table row is
# validated semantically by scripts/validate_downloads.py.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cremona_ecdata_elliptic_curve_weierstrass_coeff_i64"
COMMIT="6fedd3ab463a70e52061ebc0b04832ad19fd2e01"
RAW_BASE="https://raw.githubusercontent.com/JohnCremona/ecdata/$COMMIT"
README_SHA256="619466f9a1542c3bfeaa68b592feb903edd205c652cac59d7f21d70444203bb5"
LICENSE_SHA256="e7000d1562eb8d32209576028f36bf5caed23f01e9a99fa318063cc4684afc01"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cremona-ecdata/1.0"

mkdir -p "$DOWNLOAD_DIR/allcurves" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch() {
  local url="$1" output="$2"
  if [ -s "$output" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $output"
    return 0
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$output" "$output.part"
  curl --fail --location --silent --show-error --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$output.part" "$url"
  mv "$output.part" "$output"
}

check_sha256() {
  local expected="$1" path="$2"
  printf '%s  %s\n' "$expected" "$path" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $path" >&2
    exit 1
  }
}

fetch "$RAW_BASE/README.md" "$DOWNLOAD_DIR/README.md"
check_sha256 "$README_SHA256" "$DOWNLOAD_DIR/README.md"
fetch "$RAW_BASE/LICENSE" "$DOWNLOAD_DIR/LICENSE"
check_sha256 "$LICENSE_SHA256" "$DOWNLOAD_DIR/LICENSE"
grep -q "available under TheArtistic License 2.0" "$DOWNLOAD_DIR/README.md" || {
  echo "FATAL: README no longer carries the Artistic License 2.0 data grant" >&2
  exit 1
}
grep -q "The Artistic License 2.0" "$DOWNLOAD_DIR/LICENSE" || {
  echo "FATAL: LICENSE is not the Artistic License 2.0" >&2
  exit 1
}
echo "license_ok=1 spdx=Artistic-2.0"

count=0
while IFS=$'\t' read -r name n0 n1 size blob sha256; do
  case "$name" in '#'*|'') continue ;; esac
  fetch "$RAW_BASE/allcurves/$name" "$DOWNLOAD_DIR/allcurves/$name"
  actual="$(wc -c < "$DOWNLOAD_DIR/allcurves/$name" | tr -d ' ')"
  if [ "$actual" != "$size" ]; then
    echo "FATAL: size mismatch for $name expected=$size actual=$actual" >&2
    rm -f "$DOWNLOAD_DIR/allcurves/$name"
    exit 1
  fi
  count=$((count + 1))
done < "$RECIPE_DIR/resources.tsv"
echo "fetched_files=$count"
[ "$count" = "50" ] || { echo "FATAL: expected 50 allcurves files, got $count" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/validate_downloads.py" \
  --resources "$RECIPE_DIR/resources.tsv" \
  --download-dir "$DOWNLOAD_DIR/allcurves" \
  --out "$DOWNLOAD_DIR/validation.json"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
