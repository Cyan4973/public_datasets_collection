#!/usr/bin/env bash
# Fetch the 1,995 pinned GDC ASCAT3 gene-level copy-number TSVs listed in
# sources.tsv as 80 gzip tar bundles (POST https://api.gdc.cancer.gov/data,
# 25 file ids per bundle). Each bundle is written to a .part file, validated
# member by member (expected file_id/file_name set, size, GDC md5, TSV header)
# and only then renamed. Re-runs skip bundles already validated; curl -C -
# cannot resume a POST, so an interrupted bundle is simply re-requested.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdc_tcga_ascat3_gene_level_copy_number_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BATCH_DIR="$DOWNLOAD_DIR/batches"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
API="https://api.gdc.cancer.gov"
UA="openzl-public-datasets-gdc-ascat3-download/1.0"
EXPECTED_FILES=1995
EXPECTED_BATCHES=80
MAX_ATTEMPTS="${GDC_MAX_ATTEMPTS:-4}"

mkdir -p "$BATCH_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

rows="$(tail -n +2 "$SOURCES" | wc -l)"
[[ "$rows" = "$EXPECTED_FILES" ]] || { echo "sources.tsv has $rows rows, expected $EXPECTED_FILES" >&2; exit 1; }
echo "sources.tsv sha256=$(sha256sum "$SOURCES" | awk '{print $1}') rows=$rows"

# Small provenance probe: current GDC data release (logged, not enforced; files are pinned by UUID + md5).
curl --fail --silent --show-error --location --max-time 60 --retry 3 --retry-delay 5 \
  --user-agent "$UA" "$API/status" -o "$DOWNLOAD_DIR/gdc_status.json" \
  && echo "gdc_status $(cat "$DOWNLOAD_DIR/gdc_status.json")" \
  || echo "warning: GDC /status probe failed (continuing)"

mapfile -t BATCHES < <(tail -n +2 "$SOURCES" | cut -f1 | sort -u)
[[ "${#BATCHES[@]}" = "$EXPECTED_BATCHES" ]] || { echo "unexpected batch count ${#BATCHES[@]}" >&2; exit 1; }

done_batches=0
for batch in "${BATCHES[@]}"; do
  final="$BATCH_DIR/batch_$batch.tar.gz"
  ok="$BATCH_DIR/batch_$batch.ok"
  if [[ -s "$final" && -s "$ok" ]] && [[ "$(stat -c %s "$final")" = "$(cut -f1 "$ok")" ]]; then
    echo "cache_hit batch=$batch bytes=$(stat -c %s "$final")"
    done_batches=$((done_batches + 1))
    continue
  fi
  rm -f "$final" "$ok"
  ids_json="$BATCH_DIR/batch_$batch.ids.json"
  awk -F'\t' -v b="$batch" 'NR > 1 && $1 == b { printf "%s\"%s\"", (n++ ? "," : "{\"ids\":["), $2 } END { print "]}" }' \
    "$SOURCES" > "$ids_json"
  n_ids="$(awk -F'\t' -v b="$batch" 'NR > 1 && $1 == b' "$SOURCES" | wc -l)"
  attempt=1
  while :; do
    echo "[$(date -Is)] fetch batch=$batch files=$n_ids attempt=$attempt"
    rm -f "$final.part"
    if curl --fail --silent --show-error --location \
         --retry 10 --retry-delay 10 --retry-all-errors \
         --connect-timeout 60 --speed-limit 10240 --speed-time 180 \
         --user-agent "$UA" -H 'Content-Type: application/json' \
         --data-binary @"$ids_json" --output "$final.part" "$API/data" \
       && python3 -I "$RECIPE_DIR/scripts/ascat3_cn.py" validate-batch \
         --sources "$SOURCES" --batch "$batch" --tar "$final.part"; then
      break
    fi
    if (( attempt >= MAX_ATTEMPTS )); then
      echo "batch $batch failed after $attempt attempts" >&2
      rm -f "$final.part"
      exit 1
    fi
    attempt=$((attempt + 1))
    sleep 30
  done
  mv "$final.part" "$final"
  printf '%s\t%s\t%s\n' "$(stat -c %s "$final")" "$(sha256sum "$final" | awk '{print $1}')" "$n_ids" > "$ok"
  echo "ok batch=$batch bytes=$(stat -c %s "$final")"
  done_batches=$((done_batches + 1))
  sleep 2
done

[[ "$done_batches" = "$EXPECTED_BATCHES" ]] || { echo "only $done_batches/$EXPECTED_BATCHES batches present" >&2; exit 1; }
files="$(cat "$BATCH_DIR"/batch_*.ok | awk -F'\t' '{s += $3} END {print s}')"
[[ "$files" = "$EXPECTED_FILES" ]] || { echo "validated files $files != $EXPECTED_FILES" >&2; exit 1; }
total="$(cat "$BATCH_DIR"/batch_*.ok | awk -F'\t' '{s += $1} END {print s}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID batches=$done_batches files=$files bytes=$total"
