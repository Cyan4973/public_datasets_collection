#!/usr/bin/env bash
# Fetch the 1000 Genomes GRCh38 StrictMask FASTA files for chr12..chr22 and
# the mask README from the IGSR/EMBL-EBI FTP (HTTPS). Every file is pinned by
# size and sha256 in chromosomes.tsv (README: sha256 below), and every FASTA
# must decode to the pinned header and per-class counts.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kg_grch38_strict_accessibility_mask_codes_u8"
BASE_URL="https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000_genomes_project/working/20160622_genome_mask_GRCh38"
README_NAME="README.accessible_genome_mask.20160622"
README_SHA256="d7b06475380e209ed2133658287a859804eda41fd3bc692a404d83438561253c"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/mask_build.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/StrictMask" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$HELPER" self-test

sha_of() { sha256sum "$1" | cut -c1-64; }
size_of() { stat -c %s "$1"; }

# fetch <url> <out> <size> <sha256>: resumable into <out>.part, then pin-check and rename.
fetch() {
  local url="$1" out="$2" size="$3" sha="$4" attempt
  if [ -s "$out" ] && [ "$(size_of "$out")" -eq "$size" ] && [ "$(sha_of "$out")" = "$sha" ]; then
    echo "cache_hit $(basename "$out") bytes=$size"; return 0
  fi
  rm -f "$out"
  for attempt in 1 2; do
    if [ -f "$out.part" ] && [ "$(size_of "$out.part")" -gt "$size" ]; then rm -f "$out.part"; fi
    if [ ! -f "$out.part" ] || [ "$(size_of "$out.part")" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --max-filesize "$((size + 1))" -A "$UA" -o "$out.part" "$url" \
        || echo "  WARN: curl failed for $(basename "$out") (attempt $attempt)"
    fi
    if [ -f "$out.part" ] && [ "$(size_of "$out.part")" -eq "$size" ] && [ "$(sha_of "$out.part")" = "$sha" ]; then
      mv "$out.part" "$out"
      echo "fetched $(basename "$out") bytes=$size"
      return 0
    fi
    echo "  WARN: $(basename "$out") size/sha256 mismatch after attempt $attempt; refetching from scratch"
    rm -f "$out.part"
  done
  echo "FATAL: could not fetch $url with pinned size $size and sha256 $sha"
  exit 1
}

fetch "$BASE_URL/$README_NAME" "$DOWNLOAD_DIR/$README_NAME" 3020 "$README_SHA256"
grep -q "StrictMask DIRECTORY" "$DOWNLOAD_DIR/$README_NAME" \
  || { echo "FATAL: mask README lacks the StrictMask definition"; exit 1; }

n=0
total=0
while IFS=$'\t' read -r chrom gz_bytes gz_sha _rest; do
  [ "$chrom" = "chrom" ] && continue
  name="20160622.$chrom.mask.fasta.gz"
  out="$DOWNLOAD_DIR/StrictMask/$name"
  fetch "$BASE_URL/StrictMask/$name" "$out" "$gz_bytes" "$gz_sha"
  # Semantic check: header names the chromosome, decoded letters are all in
  # the 7-symbol alphabet and match the header and pinned per-class counts.
  python3 -I "$HELPER" check-gz "$out" "$chrom"
  n=$((n + 1))
  total=$((total + gz_bytes))
done < "$RECIPE_DIR/chromosomes.tsv"

if [ "$n" -ne 11 ]; then
  echo "FATAL: expected 11 chromosomes (chr12..chr22) in chromosomes.tsv, got $n"; exit 1
fi
echo "files=$n fasta_gz_bytes=$total"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
