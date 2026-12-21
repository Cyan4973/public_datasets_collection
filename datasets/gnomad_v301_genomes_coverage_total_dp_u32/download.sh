#!/usr/bin/env bash
# Fetch one fixed 1.25 Mb window (GRCh38 positions 31,000,001..32,250,000) of
# each chromosome chr1..chr22, chrX from the gnomAD v3.0.1 genome coverage
# summary TSV (one BGZF object, 80,942,872,512 bytes, no tabix index).
#
# The object is never fetched whole. windows.tsv pins, per chromosome, a byte
# range [range_start, range_end) that starts one BGZF block before the block
# holding the first window row and ends one block after the block holding the
# first row past the window (located by discover.py with small range probes).
# Each range is validated: exact BGZF block tiling with CRC checks, and the
# pinned before_locus -> first_locus and last_locus -> after_locus transitions
# must be visible in its edge blocks (proof that the window is whole).
# The first BGZF block (bytes 0..27219: column header + first chr1 rows) is
# fetched as well, to pin the column layout.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v301_genomes_coverage_total_dp_u32"
URL="https://gnomad-public-us-east-1.s3.amazonaws.com/release/3.0.1/coverage/genomes/gnomad.genomes.r3.0.1.coverage.summary.tsv.bgz"
OBJECT_BYTES=80942872512
OBJECT_ETAG='"e1f6d6b8417662cb09bb9eb44b6e6055-9650"'
HEADER_BYTES=27220
HEADER_SHA256="130b8ef0fdb434b48ec9c34df7080157be39911c97001b6b0f07d947bc7afab7"
N_WINDOWS=23
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/gnomad_cov.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR/ranges" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID url=$URL"

sha_of() { sha256sum "$1" | cut -c1-64; }
size_of() { stat -c %s "$1"; }

# Release identity: object size and S3 ETag must equal the pinned values.
head_out="$(curl --fail --silent --show-error --head --location --retry 5 --retry-delay 3 \
    --retry-all-errors --max-time 60 -A "$UA" "$URL" | tr -d '\r')"
remote_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
remote_etag="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
if [ "$remote_len" != "$OBJECT_BYTES" ] || [ "$remote_etag" != "$OBJECT_ETAG" ]; then
  echo "FATAL: remote object size/etag '$remote_len' $remote_etag != pinned $OBJECT_BYTES $OBJECT_ETAG"
  exit 1
fi
echo "object_ok bytes=$remote_len etag=$remote_etag"

# Bounded byte range [start, start+len) accumulated in a .part file, resuming
# from the current .part size after any failure. Each attempt is a fresh
# ranged request with stall-based abort (no hard total-time cap).
# --max-filesize rejects a server that ignores Range and sends the whole object.
fetch_range() {
  local start="$1" len="$2" out="$3"
  local part="$out.part" chunk="$out.chunk" have stalls=0
  if [ -s "$out" ] && [ "$(size_of "$out")" -eq "$len" ]; then
    echo "cache_hit $(basename "$out") bytes=$len"; return 0
  fi
  touch "$part"
  while :; do
    have="$(size_of "$part")"
    if [ "$have" -ge "$len" ]; then break; fi
    rm -f "$chunk"
    if curl --fail --silent --show-error --globoff --location \
         --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
         --max-filesize "$((len - have + 1))" \
         -r "$((start + have))-$((start + len - 1))" -A "$UA" -o "$chunk" "$URL"; then
      :
    else
      echo "  WARN: ranged request failed at have=$have for $(basename "$out")"
    fi
    if [ -s "$chunk" ]; then cat "$chunk" >> "$part"; fi
    rm -f "$chunk"
    if [ "$(size_of "$part")" -eq "$have" ]; then
      stalls=$((stalls + 1))
      if [ "$stalls" -ge 10 ]; then
        echo "FATAL: no progress after $stalls attempts for $(basename "$out")"; exit 1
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

# ---------------------------------------------------------------- header
hdr="$DOWNLOAD_DIR/header_block_0_27219.bgzf"
fetch_range 0 "$HEADER_BYTES" "$hdr"
if ! python3 -I "$HELPER" check-header "$hdr"; then
  rm -f "$hdr"; exit 1
fi
if [ "$(sha_of "$hdr")" != "$HEADER_SHA256" ]; then
  echo "FATAL: header block sha256 $(sha_of "$hdr") != pinned $HEADER_SHA256"; rm -f "$hdr"; exit 1
fi

# ---------------------------------------------------------------- windows
SUMS="$DOWNLOAD_DIR/ranges.sha256"
: > "$SUMS.tmp"
n_ranges=0
total_range_bytes=0
while IFS=$'\t' read -r chrom rstart rend before first last after rsha _rows; do
  [ "$chrom" = "chrom" ] && continue
  out="$DOWNLOAD_DIR/ranges/${chrom}_${rstart}_${rend}.bgzf"
  len=$((rend - rstart))
  fetch_range "$rstart" "$len" "$out"
  if ! python3 -I "$HELPER" check-range "$out" "$chrom" "$before" "$first" "$last" "$after"; then
    echo "FATAL: range validation failed for $chrom; removing $(basename "$out")"
    rm -f "$out"; exit 1
  fi
  sum="$(sha_of "$out")"
  if [ "$rsha" != "-" ] && [ "$rsha" != "$sum" ]; then
    echo "FATAL: range sha256 mismatch for $chrom: got $sum pinned $rsha"; exit 1
  fi
  printf '%s  %s\n' "$sum" "ranges/$(basename "$out")" >> "$SUMS.tmp"
  n_ranges=$((n_ranges + 1))
  total_range_bytes=$((total_range_bytes + len))
done < "$RECIPE_DIR/windows.tsv"
mv "$SUMS.tmp" "$SUMS"

if [ "$n_ranges" -ne "$N_WINDOWS" ]; then
  echo "FATAL: expected $N_WINDOWS window ranges, got $n_ranges"; exit 1
fi
echo "ranges=$n_ranges range_bytes=$total_range_bytes"
cat "$SUMS"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
