#!/usr/bin/env bash
# Fetch bounded byte ranges of the MalariaGEN Pf7 per-chromosome VCFs.
#
# The 14 nuclear-chromosome VCFs are 36-170 GB each and are never fetched
# whole. For each chromosome this script fetches:
#   * the tabix index (.tbi, 2-5 KB, sha256-pinned),
#   * a header range, bytes 0-131071 (sha256-pinned), whose #CHROM line must
#     list the pinned 20,864-sample column order,
#   * two core-genome window ranges (windows.tsv): RANGE_BYTES bytes starting
#     at the compressed offset (virtual_offset >> 16) of the tabix linear-index
#     entry for the 16 kb window at 30% and 70% of the chromosome length.
# Pinned start offsets are re-derived from the downloaded .tbi and must match.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="malariagen_pf7_vcf_genotype_quality_u8"
BASE_URL="${PF7_VCF_BASE_URL:-https://ngs.sanger.ac.uk/production/malaria/Resource/34/Pf7_vcf}"
README_URL="https://www.malariagen.net/wp-content/uploads/2023/11/Pf7_README_20221021.txt"
README_SHA256="e069905297609424c5708992d9113b0887dcf13b30a21edffb940e982a7fb6da"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/pf7_gq.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR/tbi" "$DOWNLOAD_DIR/header" "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

sha_of() { sha256sum "$1" | cut -c1-64; }
size_of() { stat -c %s "$1"; }

# Small exact file (whole object), sha256-pinned.
fetch_small() {
  local url="$1" out="$2" sha="$3"
  if [ -s "$out" ] && [ "$(sha_of "$out")" = "$sha" ]; then
    echo "cache_hit $(basename "$out")"; return 0
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 1000000 -A "$UA" -o "$out.part" "$url"
  if [ "$(sha_of "$out.part")" != "$sha" ]; then
    echo "FATAL: sha256 mismatch for $url (got $(sha_of "$out.part"))"; rm -f "$out.part"; exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(size_of "$out")"
}

# Bounded byte range [start, start+len) appended into a .part file, resuming
# from the current .part size after any failure. Each attempt is a fresh
# ranged request with stall-based abort (no hard total-time cap).
# --max-filesize rejects a server that ignores Range and sends the whole file.
fetch_range() {
  local url="$1" start="$2" len="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" have stalls=0
  if [ -s "$out" ] && [ "$(size_of "$out")" -eq "$len" ]; then
    echo "cache_hit $(basename "$out") bytes=$len"; return 0
  fi
  touch "$part"
  while :; do
    have="$(size_of "$part")"
    if [ "$have" -ge "$len" ]; then break; fi
    rm -f "$chunk"
    if curl --fail --silent --show-error --globoff \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         --max-filesize "$((len - have + 1))" \
         -r "$((start + have))-$((start + len - 1))" -A "$UA" -o "$chunk" "$url"; then
      :
    else
      echo "  WARN: ranged request failed at have=$have for $(basename "$out")"
    fi
    if [ -s "$chunk" ]; then cat "$chunk" >> "$part"; fi
    rm -f "$chunk"
    if [ "$(size_of "$part")" -eq "$have" ]; then
      stalls=$((stalls + 1))
      if [ "$stalls" -ge 10 ]; then
        echo "FATAL: no progress after $stalls attempts for $url"; exit 1
      fi
      sleep 10
    else
      stalls=0
    fi
  done
  if [ "$(size_of "$part")" -ne "$len" ]; then
    echo "FATAL: $(basename "$out") has $(size_of "$part") bytes, expected $len (server ignored Range?)"
    rm -f "$part"; exit 1
  fi
  mv "$part" "$out"
  echo "fetched $(basename "$out") start=$start bytes=$len"
}

fetch_small "$README_URL" "$DOWNLOAD_DIR/Pf7_README_20221021.txt" "$README_SHA256"
grep -q "fourteen for each of the autosomes" "$DOWNLOAD_DIR/Pf7_README_20221021.txt" \
  || { echo "FATAL: README does not describe the per-chromosome VCF layout"; exit 1; }

# ---------------------------------------------------------------- per chrom
while IFS=$'\t' read -r chrom vcf_bytes tbi_bytes tbi_sha hdr_bytes hdr_sha; do
  [ "$chrom" = "chrom" ] && continue
  url="$BASE_URL/$chrom.pf7.vcf.gz"
  # Release identity: the remote object size must equal the pinned size.
  remote_len="$(curl --fail --silent --show-error --head --location --retry 5 --retry-delay 3 \
      --retry-all-errors --max-time 60 -A "$UA" "$url" | tr -d '\r' \
      | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  if [ "$remote_len" != "$vcf_bytes" ]; then
    echo "FATAL: $chrom remote size '$remote_len' != pinned $vcf_bytes (release changed?)"; exit 1
  fi
  fetch_small "$url.tbi" "$DOWNLOAD_DIR/tbi/$chrom.pf7.vcf.gz.tbi" "$tbi_sha"
  hdr="$DOWNLOAD_DIR/header/$chrom.header_0_131071.bgzf"
  fetch_range "$url" 0 "$hdr_bytes" "$hdr"
  if [ "$(sha_of "$hdr")" != "$hdr_sha" ]; then
    echo "FATAL: header range sha256 mismatch for $chrom"; rm -f "$hdr"; exit 1
  fi
  python3 -I "$HELPER" check-header "$hdr" "$chrom"
done < "$RECIPE_DIR/chromosomes.tsv"

# ---------------------------------------------------------------- windows
SUMS="$DOWNLOAD_DIR/ranges.sha256"
: > "$SUMS.tmp"
n_ranges=0
total_range_bytes=0
while IFS=$'\t' read -r chrom frac win voff coff boff rbytes first_pos rsha; do
  [ "$chrom" = "chrom" ] && continue
  url="$BASE_URL/$chrom.pf7.vcf.gz"
  tbi="$DOWNLOAD_DIR/tbi/$chrom.pf7.vcf.gz.tbi"
  got_voff="$(python3 -I "$HELPER" tbi-voffset "$tbi" "$chrom" "$win")"
  if [ "$got_voff" != "$voff" ] || [ "$((voff >> 16))" != "$coff" ] || [ "$((voff & 65535))" != "$boff" ]; then
    echo "FATAL: $chrom window $win virtual offset $got_voff != pinned $voff/$coff/$boff"; exit 1
  fi
  out="$DOWNLOAD_DIR/ranges/${chrom}_f${frac}_w${win}.bgzf"
  fetch_range "$url" "$coff" "$rbytes" "$out"
  python3 -I "$HELPER" check-range "$out" "$chrom" "$boff" "$first_pos"
  sum="$(sha_of "$out")"
  if [ "$rsha" != "-" ] && [ "$rsha" != "$sum" ]; then
    echo "FATAL: range sha256 mismatch for $(basename "$out"): got $sum pinned $rsha"; exit 1
  fi
  printf '%s  %s\n' "$sum" "ranges/$(basename "$out")" >> "$SUMS.tmp"
  n_ranges=$((n_ranges + 1))
  total_range_bytes=$((total_range_bytes + rbytes))
done < "$RECIPE_DIR/windows.tsv"
mv "$SUMS.tmp" "$SUMS"

if [ "$n_ranges" -ne 28 ]; then
  echo "FATAL: expected 28 window ranges, got $n_ranges"; exit 1
fi
echo "ranges=$n_ranges range_bytes=$total_range_bytes"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
