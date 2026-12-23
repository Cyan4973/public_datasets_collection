#!/usr/bin/env bash
# Fetch the pinned resources of giab_hg008_roche_sbx_duplex_base_quality_u8.
#
# The two NIST-converted Roche Axelios 1 SBX-D BAMs (55 GB normal, 158 GB
# tumour) are never fetched whole. This script fetches:
#   * the release README and checksums.md5 (sha256-pinned),
#   * both BAIs (sha256-pinned and checked against checksums.md5),
#   * bytes 0-524287 of each BAM (sha256-pinned; holds the whole BAM header),
#   * 92 windows (windows.tsv): for each BAM, chr1..chr22,chrX and each
#     fraction f in {0.30, 0.70}, the whole BGZF blocks [start_coff, end_coff)
#     where start_coff is the compressed offset of the BAI linear-index entry
#     for the 16 kb window floor(f * ref_len / 16384) and end_coff is the first
#     later linear-index entry at least 1 MiB further on.
# Remote object sizes are pinned (release identity; the BAMs themselves are
# not md5-checked because they are 55/158 GB). Window offsets are re-derived
# from the downloaded BAI and must equal the pinned values; every window's
# BGZF framing, CRC32 and ISIZE are checked and its first record must be a
# valid alignment on the expected chromosome.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg008_roche_sbx_duplex_base_quality_u8"
BASE_URL="${HG008_SBX_BASE_URL:-https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data_somatic/HG008/Liss_lab/Hartwig_Roche-Axelios1_20260904}"
README_NAME="README_Hartwig_Roche-Axelios1_HG008-T-N_20260904.md"
README_SHA256="c71f610751504d5e3a61d477916bf964db2ef1b4d3813f0566b36a3eb9170eba"
CHECKSUMS_SHA256="051c9448b2938873838d5aea7258daaa8990fa471b811df8d259c3f12d8e77c1"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/sbx_bam.py"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
EXPECTED_WINDOWS=92

mkdir -p "$DOWNLOAD_DIR/bai" "$DOWNLOAD_DIR/header" "$DOWNLOAD_DIR/windows" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID base=$BASE_URL"

sha_of() { sha256sum "$1" | cut -c1-64; }
md5_of() { md5sum "$1" | cut -c1-32; }
size_of() { stat -c %s "$1"; }

# Whole small object, sha256-pinned.
fetch_small() {
  local url="$1" out="$2" sha="$3" maxbytes="$4"
  if [ -s "$out" ] && [ "$(sha_of "$out")" = "$sha" ]; then
    echo "cache_hit $(basename "$out")"; return 0
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
    --max-filesize "$maxbytes" -A "$UA" -o "$out.part" "$url"
  if [ "$(sha_of "$out.part")" != "$sha" ]; then
    echo "FATAL: sha256 mismatch for $url (got $(sha_of "$out.part"))"; rm -f "$out.part"; exit 1
  fi
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(size_of "$out")"
}

# Bounded byte range [start, start+len) appended into a .part file, resuming
# from the current .part size after any failure (stall-based abort, no hard
# total-time cap). --max-filesize rejects a server that ignores Range.
fetch_range() {
  local url="$1" start="$2" len="$3" out="$4"
  local part="$out.part" chunk="$out.chunk" have stalls=0
  if [ "$len" -le 0 ] || [ "$len" -gt 8000000 ]; then
    echo "FATAL: refusing range of $len bytes for $(basename "$out")"; exit 1
  fi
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

# ------------------------------------------------------------ release files
fetch_small "$BASE_URL/$README_NAME" "$DOWNLOAD_DIR/$README_NAME" "$README_SHA256" 100000
grep -q "CC0, full NIST data use policy" "$DOWNLOAD_DIR/$README_NAME" \
  || { echo "FATAL: README lacks the CC0 statement"; exit 1; }
grep -q "SBX-Duplex (SBX-D)" "$DOWNLOAD_DIR/$README_NAME" \
  || { echo "FATAL: README does not describe SBX-D mode"; exit 1; }
fetch_small "$BASE_URL/checksums.md5" "$DOWNLOAD_DIR/checksums.md5" "$CHECKSUMS_SHA256" 10000

# ------------------------------------------------------------ per BAM
declare -A BAM_FILE
while IFS=$'\t' read -r bam file bam_bytes bam_md5 bai_bytes bai_md5 bai_sha hdr_bytes hdr_sha; do
  [ "$bam" = "bam" ] && continue
  BAM_FILE[$bam]="$file"
  url="$BASE_URL/$file"
  listed_bam_md5="$(awk -v f="$file" '$2==f{print $1}' "$DOWNLOAD_DIR/checksums.md5")"
  listed_bai_md5="$(awk -v f="$file.bai" '$2==f{print $1}' "$DOWNLOAD_DIR/checksums.md5")"
  if [ "$listed_bam_md5" != "$bam_md5" ] || [ "$listed_bai_md5" != "$bai_md5" ]; then
    echo "FATAL: checksums.md5 entries for $file differ from the pinned md5s"; exit 1
  fi
  remote_len="$(curl --fail --silent --show-error --head --location --retry 5 --retry-delay 3 \
      --retry-all-errors --max-time 60 -A "$UA" "$url" | tr -d '\r' \
      | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  if [ "$remote_len" != "$bam_bytes" ]; then
    echo "FATAL: $file remote size '$remote_len' != pinned $bam_bytes (release changed?)"; exit 1
  fi
  echo "remote_size_ok $file bytes=$bam_bytes (md5 $bam_md5 pinned, not recomputed)"
  bai="$DOWNLOAD_DIR/bai/$file.bai"
  fetch_small "$url.bai" "$bai" "$bai_sha" 20000000
  if [ "$(md5_of "$bai")" != "$bai_md5" ] || [ "$(size_of "$bai")" != "$bai_bytes" ]; then
    echo "FATAL: $file.bai md5/size mismatch with checksums.md5"; exit 1
  fi
  hdr="$DOWNLOAD_DIR/header/$file.header_0_$((hdr_bytes - 1)).bgzf"
  fetch_range "$url" 0 "$hdr_bytes" "$hdr"
  if [ "$(sha_of "$hdr")" != "$hdr_sha" ]; then
    echo "FATAL: header range sha256 mismatch for $file"; rm -f "$hdr"; exit 1
  fi
  python3 -I "$HELPER" header "$hdr" | cut -c1-160
done < "$RECIPE_DIR/bams.tsv"

# ------------------------------------------------------------ windows
SUMS="$DOWNLOAD_DIR/windows.sha256"
: > "$SUMS.tmp"
n_windows=0
total_window_bytes=0
while IFS=$'\t' read -r bam chrom rid frac lwin lentry voff coff boff ecoff rbytes wsha; do
  [ "$bam" = "bam" ] && continue
  file="${BAM_FILE[$bam]}"
  url="$BASE_URL/$file"
  bai="$DOWNLOAD_DIR/bai/$file.bai"
  read -r got_voff got_ecoff < <(python3 -I "$HELPER" bai-voffsets "$bai" "$rid" "$lwin")
  if [ "$got_voff" != "$voff" ] || [ "$got_ecoff" != "$ecoff" ] \
     || [ "$((voff >> 16))" != "$coff" ] || [ "$((voff & 65535))" != "$boff" ] \
     || [ "$((ecoff - coff))" != "$rbytes" ]; then
    echo "FATAL: $bam $chrom f$frac: BAI-derived offsets $got_voff/$got_ecoff != pinned $voff/$ecoff"; exit 1
  fi
  out="$DOWNLOAD_DIR/windows/${bam}_${chrom}_f${frac}_coff${coff}.bgzf"
  fetch_range "$url" "$coff" "$rbytes" "$out"
  python3 -I "$HELPER" check-window "$out" "$boff" "$rid"
  sum="$(sha_of "$out")"
  if [ "$wsha" != "$sum" ]; then
    echo "FATAL: window sha256 mismatch for $(basename "$out"): got $sum pinned $wsha"; rm -f "$out"; exit 1
  fi
  printf '%s  %s\n' "$sum" "windows/$(basename "$out")" >> "$SUMS.tmp"
  n_windows=$((n_windows + 1))
  total_window_bytes=$((total_window_bytes + rbytes))
done < "$RECIPE_DIR/windows.tsv"
mv "$SUMS.tmp" "$SUMS"

if [ "$n_windows" -ne "$EXPECTED_WINDOWS" ]; then
  echo "FATAL: expected $EXPECTED_WINDOWS windows, got $n_windows"; exit 1
fi
echo "windows=$n_windows window_bytes=$total_window_bytes"
echo "total_download_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
