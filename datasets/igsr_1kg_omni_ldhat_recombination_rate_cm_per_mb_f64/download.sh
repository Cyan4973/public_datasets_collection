#!/usr/bin/env bash
# Fetch the 1000 Genomes Phase 1 OMNI LDhat genetic maps (IGSR
# technical/working/20130507_omni_recombination_rates): the README and the 20
# per-population tars. Each file is pinned by size and by the md5 published in
# the IGSR FTP inventory (vol1/ftp/current.tree) and by the sha256 pinned in
# scripts/populations.tsv (recorded 2026-12-23; also written to inventory.tsv). Every tar is then fully parsed: exactly 22 autosome members,
# exact header, 4 fields per row, increasing positions, Filtered in {0,1},
# Filtered=1 rows carry rate 0.0, Rate consistent with the Map(cM) increments.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64"
BASE_URL="https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/technical/working/20130507_omni_recombination_rates"
README_NAME="README_omni_recombination_20130507"
README_BYTES=1721
README_MD5="d4877450596089a98ddc9920e53110b0"
README_SHA256="3730d2450e1358c36bd20c573e8d2b0abf75e5eb6725aa713c08dc64a6fb0c19"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/omni_map.py"
POPS_TSV="$RECIPE_DIR/scripts/populations.tsv"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$HELPER" self-test

size_of() { stat -c %s "$1"; }
md5_of() { md5sum "$1" | cut -c1-32; }
sha_of() { sha256sum "$1" | cut -c1-64; }

# pins_ok <file> <size> <md5> <sha256|->
pins_ok() {
  local f="$1" size="$2" md5="$3" sha="$4"
  [ -s "$f" ] || return 1
  [ "$(size_of "$f")" -eq "$size" ] || return 1
  [ "$(md5_of "$f")" = "$md5" ] || return 1
  if [ "$sha" != "-" ]; then [ "$(sha_of "$f")" = "$sha" ] || return 1; fi
  return 0
}

# fetch <url> <out> <size> <md5> <sha256|->: resumable into <out>.part, pin-check, rename.
fetch() {
  local url="$1" out="$2" size="$3" md5="$4" sha="$5" attempt
  if pins_ok "$out" "$size" "$md5" "$sha"; then
    echo "cache_hit $(basename "$out") bytes=$size"; return 0
  fi
  rm -f "$out"
  for attempt in 1 2 3; do
    if [ -f "$out.part" ] && [ "$(size_of "$out.part")" -gt "$size" ]; then rm -f "$out.part"; fi
    if [ ! -f "$out.part" ] || [ "$(size_of "$out.part")" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --max-filesize "$((size + 1))" -A "$UA" -o "$out.part" "$url" \
        || echo "  WARN: curl failed for $(basename "$out") (attempt $attempt)"
    fi
    if pins_ok "$out.part" "$size" "$md5" "$sha"; then
      mv "$out.part" "$out"
      echo "fetched $(basename "$out") bytes=$size"
      return 0
    fi
    echo "  WARN: $(basename "$out") size/md5/sha256 mismatch after attempt $attempt; refetching from scratch"
    rm -f "$out.part"
  done
  echo "FATAL: could not fetch $url with pinned size $size md5 $md5 sha256 $sha"
  exit 1
}

fetch "$BASE_URL/$README_NAME" "$DOWNLOAD_DIR/$README_NAME" "$README_BYTES" "$README_MD5" "$README_SHA256"
grep -q "LDhat" "$DOWNLOAD_DIR/$README_NAME" || { echo "FATAL: README does not describe the LDhat maps"; exit 1; }

INVENTORY="$DOWNLOAD_DIR/inventory.tsv"
printf 'file\tbytes\tmd5\tsha256\n' > "$INVENTORY.tmp"
printf '%s\t%s\t%s\t%s\n' "$README_NAME" "$README_BYTES" "$README_MD5" "$(sha_of "$DOWNLOAD_DIR/$README_NAME")" >> "$INVENTORY.tmp"

n=0
total=0
while IFS=$'\t' read -r pop ne tar_bytes md5 sha; do
  [ "$pop" = "pop" ] && continue
  # The README must list this population with the pinned 4Ne scaling value.
  grep -qP "^${pop}\t${ne}\$" "$DOWNLOAD_DIR/$README_NAME" \
    || { echo "FATAL: README does not list $pop with Ne $ne"; exit 1; }
  name="${pop}_omni_recombination_20130507.tar"
  out="$DOWNLOAD_DIR/$name"
  fetch "$BASE_URL/$name" "$out" "$tar_bytes" "$md5" "$sha"
  python3 -I "$HELPER" check-tar "$out" "$pop"
  printf '%s\t%s\t%s\t%s\n' "$name" "$tar_bytes" "$md5" "$(sha_of "$out")" >> "$INVENTORY.tmp"
  n=$((n + 1))
  total=$((total + tar_bytes))
done < "$POPS_TSV"
mv "$INVENTORY.tmp" "$INVENTORY"

if [ "$n" -ne 20 ]; then
  echo "FATAL: expected 20 populations in populations.tsv, got $n"; exit 1
fi
echo "--- inventory (sha256 of every file) ---"
cat "$INVENTORY"
echo "populations=$n tar_bytes=$total"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
