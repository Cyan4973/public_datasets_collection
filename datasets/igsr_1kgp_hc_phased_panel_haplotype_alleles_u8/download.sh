#!/usr/bin/env bash
# Fetch bounded byte ranges of the 1000 Genomes 30x high-coverage phased panel
# (IGSR 20220422_3202_phased_SNV_INDEL_SV, SHAPEIT4.2.2, 3,202 samples).
#
# The 22 autosome phased_panel.vcf.gz files are 0.4-2.5 GB each and are never
# fetched whole. This script fetches:
#   * four small sha256-pinned documents: the collection data-reuse README,
#     the panel README PDF, 20220804_manifest.txt (md5 list) and change_log.txt,
#   * per autosome, a header range bytes 0-65535 (sha256-pinned in
#     chromosomes.tsv) whose #CHROM line must list the pinned 3,202-sample
#     column order,
#   * per autosome, two window ranges (windows.tsv) of 262,144 bytes each that
#     start at the first BGZF block boundary at or after floor(L*k/3), k = 1, 2,
#     L the pinned Content-Length of the VCF (resolved by scripts/discover.py),
#     each sha256-pinned.
# chrX (v2 file, haploid males in nonPAR) is deliberately excluded.
# The files live under a 'working/' directory, so the remote size of every VCF
# must still equal its pinned size or the download aborts.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kgp_hc_phased_panel_haplotype_alleles_u8"
COLL_URL="https://ftp.1000genomes.ebi.ac.uk/vol1/ftp/data_collections/1000G_2504_high_coverage"
BASE_URL="$COLL_URL/working/20220422_3202_phased_SNV_INDEL_SV"
VCF_NAME_PREFIX="1kGP_high_coverage_Illumina."
VCF_NAME_SUFFIX=".filtered.SNV_INDEL_SV_phased_panel.vcf.gz"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/hc_phased.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/header" "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I "$HELPER" self-test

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
# ranged request with a stall-based abort (no hard total-time cap).
# --max-filesize rejects a server that ignores Range and sends the whole file.
fetch_range() {
  local url="$1" start="$2" len="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" have stalls=0
  if [ -s "$out" ] && [ "$(size_of "$out")" -eq "$len" ]; then
    echo "cache_hit $(basename "$out") bytes=$len"; return 0
  fi
  if [ -s "$out" ]; then
    echo "FATAL: $(basename "$out") exists with unexpected size $(size_of "$out") (want $len)"; exit 1
  fi
  touch "$part"
  while :; do
    have="$(size_of "$part")"
    if [ "$have" -ge "$len" ]; then break; fi
    rm -f "$chunk"
    if curl --fail --silent --show-error --location --globoff \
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

# ---------------------------------------------------------------- documents
fetch_small "$COLL_URL/20200526_1000G_2504plus698_high_cov_data_reuse_README.txt" \
  "$DOWNLOAD_DIR/20200526_1000G_2504plus698_high_cov_data_reuse_README.txt" \
  "c91712982f3512293a19752433218a47bfa0fe413c243db0cdc282286b14bcb8"
grep -q "Byrska-Bishop" "$DOWNLOAD_DIR/20200526_1000G_2504plus698_high_cov_data_reuse_README.txt" \
  || { echo "FATAL: data-reuse README lacks the Byrska-Bishop citation"; exit 1; }
fetch_small "$BASE_URL/README_1kGP_phased_panel_110722.pdf" \
  "$DOWNLOAD_DIR/README_1kGP_phased_panel_110722.pdf" \
  "bbc6b3fe5d30b9b9a999ec600d88d15e9135078ca56c2e1dcc6d12d1f44dda13"
fetch_small "$BASE_URL/20220804_manifest.txt" "$DOWNLOAD_DIR/20220804_manifest.txt" \
  "71366add1f73a5a3283b8d89d5253f0b5b6e963032eb4a7e1862c19228c4579d"
fetch_small "$BASE_URL/change_log.txt" "$DOWNLOAD_DIR/change_log.txt" \
  "68078c4ba7b7e2f0da1cd0fe0313bfe33f4ebebbbbd3a9dff9614d42b2db2857"

# ---------------------------------------------------------------- per chrom
declare -A VCF_BYTES
n_chrom=0
while IFS=$'\t' read -r chrom vcf_bytes hdr_bytes hdr_sha; do
  [ "$chrom" = "chrom" ] && continue
  name="$VCF_NAME_PREFIX$chrom$VCF_NAME_SUFFIX"
  # The release md5 manifest must still list this exact file name.
  grep -q "^$name " "$DOWNLOAD_DIR/20220804_manifest.txt" \
    || { echo "FATAL: $name not listed in 20220804_manifest.txt"; exit 1; }
  url="$BASE_URL/$name"
  # Release identity: the remote object size must equal the pinned size.
  remote_len="$(curl --fail --silent --show-error --head --location --retry 5 --retry-delay 3 \
      --retry-all-errors --max-time 60 -A "$UA" "$url" | tr -d '\r' \
      | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  if [ "$remote_len" != "$vcf_bytes" ]; then
    echo "FATAL: $chrom remote size '$remote_len' != pinned $vcf_bytes (working/ file changed?)"; exit 1
  fi
  VCF_BYTES[$chrom]="$vcf_bytes"
  hdr="$DOWNLOAD_DIR/header/$chrom.header_0_$((hdr_bytes - 1)).bgzf"
  fetch_range "$url" 0 "$hdr_bytes" "$hdr"
  if [ "$(sha_of "$hdr")" != "$hdr_sha" ]; then
    echo "FATAL: header range sha256 mismatch for $chrom"; rm -f "$hdr"; exit 1
  fi
  python3 -I "$HELPER" check-header "$hdr" "$chrom"
  n_chrom=$((n_chrom + 1))
done < "$RECIPE_DIR/chromosomes.tsv"
if [ "$n_chrom" -ne 22 ]; then
  echo "FATAL: expected 22 autosomes in chromosomes.tsv, got $n_chrom"; exit 1
fi

# ---------------------------------------------------------------- windows
SUMS="$DOWNLOAD_DIR/ranges.sha256"
: > "$SUMS.tmp"
n_ranges=0
total_range_bytes=0
while IFS=$'\t' read -r chrom k target boff rbytes first_pos _n_rec _n_kept rsha; do
  [ "$chrom" = "chrom" ] && continue
  L="${VCF_BYTES[$chrom]}"
  # Offset rule: target = floor(L*k/3); the pinned block offset lies at or
  # just after it (the BGZF block boundary resolved by scripts/discover.py).
  if [ "$target" -ne "$((L * k / 3))" ] || [ "$boff" -lt "$target" ] || [ "$boff" -gt "$((target + 65600))" ]; then
    echo "FATAL: $chrom k=$k window offsets $target/$boff violate the floor(L*k/3) rule"; exit 1
  fi
  url="$BASE_URL/$VCF_NAME_PREFIX$chrom$VCF_NAME_SUFFIX"
  out="$DOWNLOAD_DIR/ranges/${chrom}_k${k}_${boff}.bgzf"
  fetch_range "$url" "$boff" "$rbytes" "$out"
  sum="$(sha_of "$out")"
  if [ "$rsha" != "$sum" ]; then
    echo "FATAL: range sha256 mismatch for $(basename "$out"): got $sum pinned $rsha"; rm -f "$out"; exit 1
  fi
  python3 -I "$HELPER" check-range "$out" "$chrom" "$first_pos"
  printf '%s  %s\n' "$sum" "ranges/$(basename "$out")" >> "$SUMS.tmp"
  n_ranges=$((n_ranges + 1))
  total_range_bytes=$((total_range_bytes + rbytes))
done < "$RECIPE_DIR/windows.tsv"
mv "$SUMS.tmp" "$SUMS"

if [ "$n_ranges" -ne 44 ]; then
  echo "FATAL: expected 44 window ranges, got $n_ranges"; exit 1
fi
echo "ranges=$n_ranges range_bytes=$total_range_bytes"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
