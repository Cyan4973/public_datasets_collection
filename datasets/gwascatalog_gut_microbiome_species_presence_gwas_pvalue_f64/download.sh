#!/usr/bin/env bash
# Fetch the GWAS-SSF summary-statistics files of 16 pinned, evenly spaced
# "Gut microbiome species presence" studies of the GWAS Catalog publication
# PMID 41688638 (GCST90670384..GCST90671291), plus per-study md5sum.txt,
# -meta.yaml and GWAS REST v2 study records (license, trait, snp_count), and
# the paged API study listing used to check the pinned 679-study population.
# Network I/O uses curl only; Python (-I) only parses local files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64"
FTP_BASE="https://ftp.ebi.ac.uk/pub/databases/gwas/summary_statistics"
API_BASE="https://www.ebi.ac.uk/gwas/rest/api/v2"
SELECTION="$RECIPE_DIR/scripts/selected_studies.tsv"
PINNED="$RECIPE_DIR/scripts/species_presence_accessions.txt"
HELPER="$RECIPE_DIR/scripts/gwas_pvalue.py"
UA="openzl-public-datasets-gwascatalog/1.0"

case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL/sumstats" "$DL/study" "$DL/listing" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

# Small files (JSON, YAML, md5 lists). The EBI FTP host frequently answers
# 000/503 through proxies, so retry generously; --max-time is fine here.
small_get() { # url out max_bytes
  local url="$1" out="$2" max="$3" attempt
  for attempt in $(seq 1 12); do
    if curl --fail --silent --show-error --location --retry 20 --retry-all-errors --retry-delay 10 \
        --max-time 300 --max-filesize "$max" --user-agent "$UA" --output "$out.part" "$url"; then
      if [ -s "$out.part" ]; then mv "$out.part" "$out"; return 0; fi
    fi
    echo "small_get attempt $attempt failed for $url; sleeping"
    rm -f "$out.part"; sleep 15
  done
  echo "FATAL: could not fetch $url" >&2; exit 1
}

# Big files: resumable, stall-based abort (never --max-time), .part then rename.
big_get() { # url out expected_bytes
  local url="$1" out="$2" want="$3" attempt have
  for attempt in $(seq 1 30); do
    have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
    if [ "$have" -gt "$want" ]; then echo "oversized partial $out.part; restarting"; rm -f "$out.part"; have=0; fi
    if [ "$have" -eq "$want" ]; then break; fi
    curl -fL -C - --retry 20 --retry-all-errors --retry-delay 10 \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --output "$out.part" "$url" || echo "curl exit $? on $url at byte $have (attempt $attempt); resuming"
    have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
    if [ "$have" -eq "$want" ]; then break; fi
    sleep 15
  done
  have=0; [ -f "$out.part" ] && have=$(stat -c %s "$out.part")
  if [ "$have" -ne "$want" ]; then echo "FATAL: $url incomplete ($have of $want bytes)" >&2; exit 1; fi
  mv "$out.part" "$out"
}

# ---- 1. API listing of the publication (informational: drift only warns; the
#         per-study API record in step 2 is the authoritative, fatal check) ----
pages=()
for p in 0 1 2 3 4 5 6 7; do
  small_get "$API_BASE/studies?pubmed_id=41688638&size=200&page=$p" "$DL/listing/page_$p.json" 5000000
  pages+=("$DL/listing/page_$p.json")
done
python3 -I "$HELPER" check-listing --pages "${pages[@]}" --pinned "$PINNED" --selection "$SELECTION"

# ---- 2. per study: API record + meta.yaml + md5sum.txt, then the tsv.gz -------
n=0
total=0
while IFS=$'\t' read -r acc rangedir rank gz_bytes gz_md5 trait <&3; do
  [ "$acc" = "accession" ] && continue
  n=$((n + 1))
  sdir="$FTP_BASE/$rangedir/$acc"
  small_get "$API_BASE/studies/$acc" "$DL/study/$acc.api.json" 1000000
  small_get "$sdir/$acc.tsv.gz-meta.yaml" "$DL/study/$acc.tsv.gz-meta.yaml" 1000000
  small_get "$sdir/md5sum.txt" "$DL/study/$acc.md5sum.txt" 100000
  python3 -I "$HELPER" check-study --api "$DL/study/$acc.api.json" \
    --meta "$DL/study/$acc.tsv.gz-meta.yaml" --md5 "$DL/study/$acc.md5sum.txt" \
    --accession "$acc" --gz-md5 "$gz_md5"

  out="$DL/sumstats/$acc.tsv.gz"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$gz_bytes" ] && \
     [ "$(md5sum "$out" | cut -d' ' -f1)" = "$gz_md5" ]; then
    echo "cache_hit $acc"
  else
    rm -f "$out"
    echo "[$(date -Is)] $n/16 $acc ($gz_bytes bytes) $trait"
    big_get "$sdir/$acc.tsv.gz" "$out" "$gz_bytes"
    got_md5="$(md5sum "$out" | cut -d' ' -f1)"
    if [ "$got_md5" != "$gz_md5" ]; then
      echo "FATAL: $acc md5 $got_md5 != pinned $gz_md5; removing" >&2
      rm -f "$out"; exit 1
    fi
  fi
  python3 -I "$HELPER" check-head --file "$out"
  total=$((total + gz_bytes))
done 3< "$SELECTION"

if [ "$n" -ne 16 ]; then echo "FATAL: processed $n studies, expected 16" >&2; exit 1; fi
echo "sumstats_bytes_total=$total studies=$n"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
