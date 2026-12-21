#!/usr/bin/env bash
# Fetch the 396 pinned GDC TCGA "STAR - Counts" gene expression files listed in
# sources.tsv (GET https://api.gdc.cancer.gov/data/<file_id>, ~4.23 MB TSV each,
# 1,676,940,606 bytes total). Each file goes to a .part file (resumable with
# curl -C -), is validated (exact size, GDC md5, gene model line, header,
# 60,660 ENSG rows in the pinned GENCODE v36 order, 4-decimal non-negative
# tpm_unstranded summing to ~1e6) and only then renamed; a .ok marker records
# size and md5 so re-runs skip validated files.
# GDC notes: plain HTTP/2 through the proxy returned "Empty reply from server",
# so every transfer uses --http1.1 and --retry-all-errors.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdc_tcga_star_gene_expression_tpm_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FILE_DIR="$DOWNLOAD_DIR/files"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
API="https://api.gdc.cancer.gov"
UA="openzl-public-datasets-gdc-star-tpm-download/1.0"
EXPECTED_FILES=396
EXPECTED_BYTES=1676940606
MAX_ATTEMPTS="${GDC_MAX_ATTEMPTS:-4}"

mkdir -p "$FILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

rows="$(tail -n +2 "$SOURCES" | wc -l)"
[[ "$rows" = "$EXPECTED_FILES" ]] || { echo "sources.tsv has $rows rows, expected $EXPECTED_FILES" >&2; exit 1; }
sum_bytes="$(tail -n +2 "$SOURCES" | awk -F'\t' '{s += $4} END {print s}')"
[[ "$sum_bytes" = "$EXPECTED_BYTES" ]] || { echo "sources.tsv bytes $sum_bytes != $EXPECTED_BYTES" >&2; exit 1; }
echo "sources.tsv sha256=$(sha256sum "$SOURCES" | awk '{print $1}') rows=$rows bytes=$sum_bytes"

# Small provenance probe: current GDC data release (logged, not enforced; files are pinned by UUID + md5).
curl --http1.1 --fail --silent --show-error --location --max-time 60 --retry 3 --retry-delay 5 \
  --user-agent "$UA" "$API/status" -o "$DOWNLOAD_DIR/gdc_status.json" \
  && echo "gdc_status $(cat "$DOWNLOAD_DIR/gdc_status.json")" \
  || echo "warning: GDC /status probe failed (continuing)"

n=0
done_files=0
while IFS=$'\t' read -r file_id file_name md5 size project _rest; do
  n=$((n + 1))
  final="$FILE_DIR/$file_id.tsv"
  ok="$FILE_DIR/$file_id.ok"
  if [[ -s "$final" && -s "$ok" ]] && [[ "$(cat "$ok")" = "$size $md5" ]] \
     && [[ "$(stat -c %s "$final")" = "$size" ]]; then
    done_files=$((done_files + 1))
    continue
  fi
  rm -f "$final" "$ok"
  attempt=1
  while :; do
    part="$final.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size )); then rm -f "$part"; fi
    fetched=0
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") == size )); then
      fetched=1
    elif curl --http1.1 --fail --silent --show-error --location -C - \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" --output "$part" "$API/data/$file_id"; then
      fetched=1
    fi
    if (( fetched )) && python3 -I "$RECIPE_DIR/scripts/star_tpm.py" validate-file \
         --sources "$SOURCES" --file-id "$file_id" --path "$part" > /dev/null; then
      break
    fi
    echo "[$(date -Is)] file $n/$rows $file_id ($project) failed attempt $attempt"
    rm -f "$part"
    if (( attempt >= MAX_ATTEMPTS )); then
      echo "file $file_id failed after $attempt attempts" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    sleep 20
  done
  mv "$part" "$final"
  printf '%s %s' "$size" "$md5" > "$ok"
  done_files=$((done_files + 1))
  if (( n % 25 == 0 )); then echo "[$(date -Is)] ok $n/$rows last=$file_id ($project)"; fi
done < <(tail -n +2 "$SOURCES" | cut -f1,2,3,4,5)

[[ "$done_files" = "$EXPECTED_FILES" ]] || { echo "only $done_files/$EXPECTED_FILES files present" >&2; exit 1; }
total="$(for f in "$FILE_DIR"/*.tsv; do stat -c %s "$f"; done | awk '{s += $1} END {print s}')"
[[ "$total" = "$EXPECTED_BYTES" ]] || { echo "downloaded bytes $total != $EXPECTED_BYTES" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$done_files bytes=$total"
