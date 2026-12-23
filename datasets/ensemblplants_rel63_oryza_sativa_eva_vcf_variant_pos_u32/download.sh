#!/usr/bin/env bash
# Fetch the pinned Ensembl Plants release-63 rice (Oryza sativa Japonica,
# IRGSP-1.0) germline VCF, its CSI index, the directory CHECKSUMS/README, and
# the two rights pages; validate identity (size, Ensembl BSD sum), the VCF
# header, BGZF integrity, and the CSI per-chromosome record counts.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ensemblplants_rel63_oryza_sativa_eva_vcf_variant_pos_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/vcfpos.py"
TABLE="$RECIPE_DIR/scripts/chromosomes.tsv"
UA="openzl-public-datasets-ensemblplants-vcf/1.0"
BASE="https://ftp.ensemblgenomes.ebi.ac.uk/pub/plants/release-63/variation/vcf/oryza_sativa"
VCF_SIZE=652908254
VCF_BSD_SUM="44903 637606"
VCF_SHA256="14a542d6d2a3c9506b432ee80ed089db8682eca87bf9e282360b8cd5372a2474"   # pinned after the first download (2026-12-23)
CSI_SHA256="b3ebf2324ce7706fd9d919de26c972c6ce70a4357086ef563be1f5937602760a"
CSI_SIZE=234172
CSI_BSD_SUM="24898 229"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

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

bsd_sum() { sum -r "$1" | awk '{print $1+0, $2+0}'; }

# --- rights texts + directory metadata ----------------------------------------
fetch_small "https://plants.ensembl.org/info/about/legal/disclaimer.html" "$DOWNLOAD_DIR/ensembl_plants_disclaimer.html"
fetch_small "https://www.ebi.ac.uk/eva/?Help" "$DOWNLOAD_DIR/eva_help.html"
python3 -I "$TOOL" check-license --download-dir "$DOWNLOAD_DIR"
# CHECKSUMS and README are re-fetched every run (tiny) so drift is detected.
rm -f "$DOWNLOAD_DIR/CHECKSUMS" "$DOWNLOAD_DIR/README"
fetch_small "$BASE/CHECKSUMS" "$DOWNLOAD_DIR/CHECKSUMS"
fetch_small "$BASE/README" "$DOWNLOAD_DIR/README"
python3 -I "$TOOL" check-checksums --checksums "$DOWNLOAD_DIR/CHECKSUMS"
grep -q "All germline variations from the current Ensembl release" "$DOWNLOAD_DIR/README" \
  || { echo "FATAL: README lacks the germline-VCF description" >&2; exit 1; }
sha256sum "$DOWNLOAD_DIR"/ensembl_plants_disclaimer.html "$DOWNLOAD_DIR"/eva_help.html "$DOWNLOAD_DIR"/CHECKSUMS "$DOWNLOAD_DIR"/README

# --- CSI index -------------------------------------------------------------------
CSI="$DOWNLOAD_DIR/oryza_sativa.vcf.gz.csi"
fetch_small "$BASE/oryza_sativa.vcf.gz.csi" "$CSI"
[ "$(wc -c < "$CSI" | tr -d ' ')" = "$CSI_SIZE" ] || { echo "FATAL: CSI size $(wc -c < "$CSI") != $CSI_SIZE" >&2; rm -f "$CSI"; exit 1; }
[ "$(sha256sum "$CSI" | awk '{print $1}')" = "$CSI_SHA256" ] || { echo "FATAL: CSI sha256 drift" >&2; rm -f "$CSI"; exit 1; }
[ "$(bsd_sum "$CSI")" = "$(echo "$CSI_BSD_SUM" | awk '{print $1+0, $2+0}')" ] || { echo "FATAL: CSI BSD sum $(bsd_sum "$CSI") != $CSI_BSD_SUM" >&2; rm -f "$CSI"; exit 1; }
python3 -I "$TOOL" check-csi --csi "$CSI" --table "$TABLE"

# --- the VCF (resumable) ---------------------------------------------------------
VCF="$DOWNLOAD_DIR/oryza_sativa.vcf.gz"
if [ -f "$VCF" ] && [ "$(wc -c < "$VCF" | tr -d ' ')" = "$VCF_SIZE" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $VCF"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$VCF" "$VCF.part"
  remote_len="$(curl --fail --silent --show-error --location --head --max-time 120 \
    --retry 5 --retry-delay 3 --retry-all-errors --user-agent "$UA" "$BASE/oryza_sativa.vcf.gz" \
    | tr -d '\r' | awk 'tolower($1)=="content-length:" {v=$2} END {print v}')"
  [ "$remote_len" = "$VCF_SIZE" ] || { echo "FATAL: remote VCF Content-Length '$remote_len' != pinned $VCF_SIZE" >&2; exit 1; }
  attempt=0
  while :; do
    have=0
    [ -f "$VCF.part" ] && have="$(wc -c < "$VCF.part" | tr -d ' ')"
    if [ "$have" -eq "$VCF_SIZE" ]; then break; fi
    if [ "$have" -gt "$VCF_SIZE" ]; then echo "FATAL: $VCF.part larger than pinned size" >&2; rm -f "$VCF.part"; exit 1; fi
    attempt=$((attempt + 1))
    [ "$attempt" -le 20 ] || { echo "FATAL: VCF incomplete after 20 attempts ($have/$VCF_SIZE)" >&2; exit 1; }
    echo "vcf_fetch attempt=$attempt have=$have"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$VCF.part" "$BASE/oryza_sativa.vcf.gz" || { echo "WARN: curl rc=$?; resuming" >&2; sleep 5; }
  done
  got_sum="$(bsd_sum "$VCF.part")"
  if [ "$got_sum" != "$(echo "$VCF_BSD_SUM" | awk '{print $1+0, $2+0}')" ]; then
    echo "FATAL: VCF BSD sum '$got_sum' != pinned '$VCF_BSD_SUM'; removing" >&2
    rm -f "$VCF.part"
    exit 1
  fi
  mv "$VCF.part" "$VCF"
fi
[ "$(bsd_sum "$VCF")" = "$(echo "$VCF_BSD_SUM" | awk '{print $1+0, $2+0}')" ] || { echo "FATAL: VCF BSD sum mismatch" >&2; exit 1; }
vcf_sha="$(sha256sum "$VCF" | awk '{print $1}')"
echo "vcf_sha256=$vcf_sha"
if [ -n "$VCF_SHA256" ] && [ "$vcf_sha" != "$VCF_SHA256" ]; then
  echo "FATAL: VCF sha256 $vcf_sha != pinned $VCF_SHA256" >&2
  exit 1
fi

# --- semantic validation -------------------------------------------------------------
python3 -I "$TOOL" check-header --vcf "$VCF"
gzip -t "$VCF" || { echo "FATAL: VCF fails gzip integrity test" >&2; exit 1; }
echo "gzip_ok"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
