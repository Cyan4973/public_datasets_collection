#!/usr/bin/env bash
# Download the pinned UCSC galGal3 per-base quality file (galGal3.quals.fa.gz),
# the chromInfo table (record lengths), the chromosome AGP tarball (gap and
# finished-clone layout), md5sum.txt and the bigZips README (WUGSC notice).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ucsc_galgal3_quals_assembly_consensus_quality_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ucsc-galgal3-quals/1.0"

HOST="https://hgdownload.soe.ucsc.edu/goldenPath/galGal3"
QUALS_URL="$HOST/bigZips/galGal3.quals.fa.gz"
MD5SUM_URL="$HOST/bigZips/md5sum.txt"
README_URL="$HOST/bigZips/README.txt"
AGP_URL="$HOST/bigZips/chromAgp.tar.gz"
CHROMINFO_URL="$HOST/database/chromInfo.txt.gz"

QUALS_BYTES=130659267
QUALS_MD5="0ae45eff68c4179c71ff52729057442e"
AGP_BYTES=2057989
AGP_MD5="cb6ff3ea319be91890f39f2349d19c65"
AGP_SHA256="57f1a67952b677183a5cd15c9f0e63ca908c4c3f536cd716378467fce3570f64"
CHROMINFO_BYTES=483
CHROMINFO_SHA256="95d7b82d1c168d47ba7c9915dd2f22611ca3d41c4e4e4c3f9f2eaff8279dd4b1"
MD5SUM_SHA256="8a4d910aef7a8f96d167e44379e10a7a5ebf6a0e656bc1c06899a3f79a57fd77"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

fetch_small() {
  local url="$1" out="$2"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    echo "cache_hit $out"
    return
  fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}

check_size() {
  local expected="$1" path="$2" actual
  actual="$(wc -c < "$path" | tr -d ' ')"
  [ "$actual" = "$expected" ] || { echo "FATAL: $path is $actual bytes, expected $expected" >&2; exit 1; }
}

check_sha256() {
  local expected="$1" path="$2"
  printf '%s  %s\n' "$expected" "$path" | sha256sum --check --status || {
    echo "FATAL: SHA-256 mismatch for $path (got $(sha256sum "$path" | cut -d' ' -f1))" >&2
    exit 1
  }
}

check_md5() {
  local expected="$1" path="$2"
  printf '%s  %s\n' "$expected" "$path" | md5sum --check --status || {
    echo "FATAL: MD5 mismatch for $path (got $(md5sum "$path" | cut -d' ' -f1))" >&2
    exit 1
  }
}

require_phrase() {
  local path="$1" phrase="$2"
  # Materialize first: `producer | grep -q` under pipefail can fail via SIGPIPE.
  local flat
  flat="$(tr -s ' \t\r\n' ' ' < "$path")"
  if ! grep -qiF -- "$phrase" <<< "$flat"; then
    echo "FATAL: $path lacks expected text: $phrase" >&2
    exit 1
  fi
}

# --- license notice (WUGSC free-use terms in the bigZips README) --------------
fetch_small "$README_URL" "$DOWNLOAD_DIR/README.txt"
require_phrase "$DOWNLOAD_DIR/README.txt" "The Chicken sequence is made freely available to the community by the Genome Sequencing Center, Washington University School of Medicine"
require_phrase "$DOWNLOAD_DIR/README.txt" "The data may be freely downloaded, used in analyses, and repackaged in databases."
require_phrase "$DOWNLOAD_DIR/README.txt" "Any redistribution of the data should carry this notice."
require_phrase "$DOWNLOAD_DIR/README.txt" "galGal3.quals.fa.gz - quality scores in fasta file format"
sha256sum "$DOWNLOAD_DIR/README.txt"
echo "license_text_ok=1"

# --- md5sum.txt (upstream checksums) ------------------------------------------
fetch_small "$MD5SUM_URL" "$DOWNLOAD_DIR/md5sum.txt"
check_sha256 "$MD5SUM_SHA256" "$DOWNLOAD_DIR/md5sum.txt"
grep -qx "$QUALS_MD5  galGal3.quals.fa.gz" "$DOWNLOAD_DIR/md5sum.txt" || { echo "FATAL: md5sum.txt lacks pinned quals md5" >&2; exit 1; }
grep -qx "$AGP_MD5  chromAgp.tar.gz" "$DOWNLOAD_DIR/md5sum.txt" || { echo "FATAL: md5sum.txt lacks pinned AGP md5" >&2; exit 1; }
echo "md5sum_ok"

# --- chromInfo (record lengths) -----------------------------------------------
fetch_small "$CHROMINFO_URL" "$DOWNLOAD_DIR/chromInfo.txt.gz"
check_size "$CHROMINFO_BYTES" "$DOWNLOAD_DIR/chromInfo.txt.gz"
check_sha256 "$CHROMINFO_SHA256" "$DOWNLOAD_DIR/chromInfo.txt.gz"
gzip -t "$DOWNLOAD_DIR/chromInfo.txt.gz"
echo "chrominfo_ok"

# --- chromosome AGP tarball (gap / finished-clone layout) ---------------------
fetch_small "$AGP_URL" "$DOWNLOAD_DIR/chromAgp.tar.gz"
check_size "$AGP_BYTES" "$DOWNLOAD_DIR/chromAgp.tar.gz"
check_md5 "$AGP_MD5" "$DOWNLOAD_DIR/chromAgp.tar.gz"
check_sha256 "$AGP_SHA256" "$DOWNLOAD_DIR/chromAgp.tar.gz"
# Capture the listing first: `tar | grep -q` under pipefail fails when grep
# exits early and tar is killed by SIGPIPE.
agp_list="$(tar -tzf "$DOWNLOAD_DIR/chromAgp.tar.gz")"
for agp_member in 1/chr1.agp 28/chr28.agp E22C19W28_E50C23/chrE22C19W28_E50C23.agp E64/chrE64.agp; do
  grep -qx -- "$agp_member" <<< "$agp_list" || { echo "FATAL: AGP tarball lacks $agp_member" >&2; exit 1; }
done
echo "agp_members=$(wc -l <<< "$agp_list")"
echo "agp_ok"

# --- quality FASTA (125 MB, resumable) ------------------------------------------
quals="$DOWNLOAD_DIR/galGal3.quals.fa.gz"
if [ -s "$quals" ] && [ "$(wc -c < "$quals" | tr -d ' ')" = "$QUALS_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $quals"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$quals.part"
  rm -f "$quals"
  if [ -f "$quals.part" ] && [ "$(wc -c < "$quals.part" | tr -d ' ')" -gt "$QUALS_BYTES" ]; then
    rm -f "$quals.part"
  fi
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$quals.part" "$QUALS_URL"
  mv "$quals.part" "$quals"
fi
check_size "$QUALS_BYTES" "$quals"
check_md5 "$QUALS_MD5" "$quals"
sha256sum "$quals"
gzip -t "$quals"
python3 -I "$RECIPE_DIR/scripts/galgal3_quals.py" precheck --quals "$quals"
echo "quals_ok bytes=$QUALS_BYTES md5=$QUALS_MD5"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
