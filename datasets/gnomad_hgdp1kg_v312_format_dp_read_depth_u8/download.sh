#!/usr/bin/env bash
# Fetch bounded byte ranges of the gnomAD v3.1.2 HGDP + 1000 Genomes
# per-chromosome joint-call VCFs (autosomes chr1..chr22).
#
# The VCFs are 55-295 GB each and are never fetched whole. For each autosome
# this script fetches:
#   * the tabix index (.tbi, 42-265 KB, sha256-pinned),
#   * a header range, bytes 0-131071 (sha256-pinned), whose #CHROM line must
#     list the pinned 4,151-sample column order,
# and then the 20,664 short site ranges of windows.tsv: 98,304 bytes starting
# at the compressed offset (virtual_offset >> 16) of every 8th tabix
# linear-index entry (one 16 kb window per 131 kb). The build emits at most
# one record per range. Remote object size and S3 ETag are checked against
# chromosomes.tsv, every planned offset is re-derived from the downloaded .tbi,
# and every range's first-record position and sha256 are checked against the
# pins in windows.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_hgdp1kg_v312_format_dp_read_depth_u8"
BASE_URL="https://gnomad-public-us-east-1.s3.amazonaws.com/release/3.1.2/vcf/genomes"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/gnomad_dp.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
EXPECTED_RANGES=20664
PARALLEL=16
BATCH=400

mkdir -p "$DOWNLOAD_DIR/tbi" "$DOWNLOAD_DIR/header" "$DOWNLOAD_DIR/sites" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

python3 -I -B "$HELPER" selftest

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

# ---------------------------------------------------------------- per chrom
n_chroms=0
while IFS=$'\t' read -r chrom contig_len vcf_bytes vcf_etag tbi_bytes tbi_sha hdr_bytes hdr_sha; do
  [ "$chrom" = "chrom" ] && continue
  url="$BASE_URL/gnomad.genomes.v3.1.2.hgdp_tgp.$chrom.vcf.bgz"
  # Release identity: remote object size and ETag must equal the pinned values.
  head_out="$(curl --fail --silent --show-error --head --location --retry 5 --retry-delay 3 \
      --retry-all-errors --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  remote_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  remote_etag="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="etag:"{v=$2} END{print v}' | tr -d '"')"
  if [ "$remote_len" != "$vcf_bytes" ] || [ "$remote_etag" != "$vcf_etag" ]; then
    echo "FATAL: $chrom remote size/etag '$remote_len'/'$remote_etag' != pinned $vcf_bytes/$vcf_etag"; exit 1
  fi
  tbi="$DOWNLOAD_DIR/tbi/$chrom.vcf.bgz.tbi"
  fetch_small "$url.tbi" "$tbi" "$tbi_sha"
  if [ "$(size_of "$tbi")" -ne "$tbi_bytes" ]; then
    echo "FATAL: $chrom .tbi size mismatch"; exit 1
  fi
  hdr="$DOWNLOAD_DIR/header/$chrom.header_0_131071.bgzf"
  fetch_range "$url" 0 "$hdr_bytes" "$hdr"
  if [ "$(sha_of "$hdr")" != "$hdr_sha" ]; then
    echo "FATAL: header range sha256 mismatch for $chrom"; rm -f "$hdr"; exit 1
  fi
  python3 -I -B "$HELPER" check-header "$hdr" "$chrom" "$contig_len"
  n_chroms=$((n_chroms + 1))
done < "$RECIPE_DIR/chromosomes.tsv"
if [ "$n_chroms" -ne 22 ]; then
  echo "FATAL: expected 22 autosomes, got $n_chroms"; exit 1
fi

# ---------------------------------------------------------------- site ranges
# The 44 contiguous 12 MB windows of the first recipe version are obsolete.
if [ -d "$DOWNLOAD_DIR/ranges" ]; then
  echo "removing obsolete contiguous-window ranges ($(du -sb "$DOWNLOAD_DIR/ranges" | cut -f1) bytes)"
  rm -rf "$DOWNLOAD_DIR/ranges" "$DOWNLOAD_DIR/ranges.sha256"
fi
PLAN="$RECIPE_DIR/windows.tsv"
n_plan="$(($(wc -l < "$PLAN") - 1))"
if [ "$n_plan" -ne "$EXPECTED_RANGES" ]; then
  echo "FATAL: windows.tsv lists $n_plan ranges, expected $EXPECTED_RANGES"; exit 1
fi
python3 -I -B "$HELPER" check-plan "$PLAN" "$RECIPE_DIR/chromosomes.tsv" "$DOWNLOAD_DIR/tbi"
python3 -I -B "$HELPER" site-prune "$PLAN" "$DOWNLOAD_DIR/sites"

# Batched parallel curl (one config per BATCH ranges). A range is promoted
# from .part only at its exact length; short or failed transfers are dropped
# and refetched in the next round (ranges are 96 KiB, so a fresh request is
# the resume unit). --max-filesize rejects a server that ignores Range.
CFG_DIR="$DOWNLOAD_DIR/curl_cfg"
round=0
while :; do
  round=$((round + 1))
  rm -rf "$CFG_DIR"; mkdir -p "$CFG_DIR"
  cfg_out="$(python3 -I -B "$HELPER" site-config "$PLAN" "$DOWNLOAD_DIR/sites" \
      "$BASE_URL" "$UA" "$CFG_DIR/batch_" "$BATCH")"
  read -r n_todo n_cfg <<< "$cfg_out"
  echo "[$(date -Is)] round $round: ranges_to_fetch=$n_todo batches=$n_cfg"
  if [ "$n_todo" -eq 0 ]; then break; fi
  if [ "$round" -gt 8 ]; then
    echo "FATAL: $n_todo ranges still missing after $((round - 1)) rounds"; exit 1
  fi
  if [ "$round" -gt 1 ]; then sleep 15; fi
  for cfg in "$CFG_DIR"/batch_*.cfg; do
    if ! curl --parallel --parallel-max "$PARALLEL" --silent --show-error --config "$cfg"; then
      echo "  WARN: some transfers failed in $(basename "$cfg"); they are retried next round"
    fi
    python3 -I -B "$HELPER" site-finalize "$PLAN" "$DOWNLOAD_DIR/sites" | sed "s/^/  $(basename "$cfg") /"
  done
done
rm -rf "$CFG_DIR"

# Validate every range: BGZF blocks, record start at the virtual offset,
# chrom, and the pinned first_pos / sha256 ("pending" only before pinning).
python3 -I -B "$HELPER" check-sites "$PLAN" "$DOWNLOAD_DIR/sites" "$DOWNLOAD_DIR/sites.observed.tsv"
if grep -q pending "$PLAN"; then
  echo "NOTE: windows.tsv still has pending pins; copy first_pos/sha256 from sites.observed.tsv"
fi
echo "ranges=$n_plan range_bytes=$(du -sb "$DOWNLOAD_DIR/sites" | cut -f1)"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
