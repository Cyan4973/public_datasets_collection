#!/usr/bin/env bash
# Fetch the 9,879 pinned GDC TCGA miRNA Expression Quantification files listed
# in sources.tsv (496,702,877 bytes of TSV) as 99 tar.gz bundles of up to 100
# files each: POST https://api.gdc.cancer.gov/data {"ids": [...]} (about 0.8 MB
# per bundle, ~80 MB total). A bundle is generated per request (its tar
# timestamps differ), so it is not byte-resumable: a failed or invalid bundle
# is re-requested whole. Each bundle goes to a .part file, is validated by
# scripts/mirna_rpm.py validate-batch (exact member set, sizes, GDC md5s,
# header, pinned 1,881-row miRNA order, 6-decimal RPM consistent with
# read_count, RPM sum 1e6) and only then renamed; a .ok marker records the
# bundle's id-list hash and file sha256 so re-runs skip validated bundles.
# GDC notes: transfers use --http1.1 (HTTP/2 through the proxy has returned
# "Empty reply from server" for GDC) and --retry-all-errors; stall-based
# --speed-limit/--speed-time instead of --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gdc_tcga_mirnaseq_mirna_reads_per_million_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
BATCH_DIR="$DOWNLOAD_DIR/batches"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/mirna_rpm.py"
API="https://api.gdc.cancer.gov"
UA="openzl-public-datasets-gdc-mirna-rpm-download/1.0"
EXPECTED_FILES=9879
EXPECTED_BYTES=496702877
EXPECTED_SOURCES_SHA256="d87a45f9b4faf18274b2bb125af8311bde6cbffeb50c547d902e34078d062009"
MAX_ATTEMPTS="${GDC_MAX_ATTEMPTS:-5}"

mkdir -p "$BATCH_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

sources_sha="$(sha256sum "$SOURCES" | awk '{print $1}')"
[[ "$sources_sha" = "$EXPECTED_SOURCES_SHA256" ]] || { echo "sources.tsv sha256 $sources_sha != pinned" >&2; exit 1; }
rows="$(tail -n +2 "$SOURCES" | wc -l)"
[[ "$rows" = "$EXPECTED_FILES" ]] || { echo "sources.tsv has $rows rows, expected $EXPECTED_FILES" >&2; exit 1; }
sum_bytes="$(tail -n +2 "$SOURCES" | awk -F'\t' '{s += $4} END {print s}')"
[[ "$sum_bytes" = "$EXPECTED_BYTES" ]] || { echo "sources.tsv bytes $sum_bytes != $EXPECTED_BYTES" >&2; exit 1; }
echo "sources.tsv sha256=$sources_sha rows=$rows tsv_bytes=$sum_bytes"

# Small provenance probe: current GDC data release (logged, not enforced; files are pinned by UUID + md5).
curl --http1.1 --fail --silent --show-error --location --max-time 60 --retry 3 --retry-delay 5 \
  --user-agent "$UA" "$API/status" -o "$DOWNLOAD_DIR/gdc_status.json" \
  && echo "gdc_status $(cat "$DOWNLOAD_DIR/gdc_status.json")" \
  || echo "warning: GDC /status probe failed (continuing)"

python3 -I "$TOOL" selftest --tmp-dir "$DOWNLOAD_DIR"
n_batches="$(python3 -I "$TOOL" count-batches --sources "$SOURCES")"
echo "batches=$n_batches"

done_batches=0
for (( k = 0; k < n_batches; k++ )); do
  tag="$(printf 'batch_%04d' "$k")"
  final="$BATCH_DIR/$tag.tar.gz"
  part="$final.part"
  ok="$BATCH_DIR/$tag.ok"
  ids="$BATCH_DIR/$tag.ids.json"
  python3 -I "$TOOL" batch-ids --sources "$SOURCES" --batch "$k" > "$ids"
  ids_sha="$(sha256sum "$ids" | awk '{print $1}')"
  if [[ -s "$final" && -s "$ok" ]] \
     && [[ "$(cat "$ok")" = "$ids_sha $(sha256sum "$final" | awk '{print $1}')" ]]; then
    done_batches=$((done_batches + 1))
    continue
  fi
  rm -f "$final" "$ok"
  attempt=1
  while :; do
    rm -f "$part"
    if curl --http1.1 --fail --silent --show-error --location \
         --retry 10 --retry-delay 5 --retry-all-errors \
         --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
         --user-agent "$UA" -X POST -H 'Content-Type: application/json' \
         --data-binary "@$ids" --output "$part" "$API/data" \
       && python3 -I "$TOOL" validate-batch --sources "$SOURCES" --batch "$k" --path "$part"; then
      break
    fi
    echo "[$(date -Is)] $tag failed attempt $attempt"
    if (( attempt >= MAX_ATTEMPTS )); then
      rm -f "$part"
      echo "$tag failed after $attempt attempts" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    sleep 20
  done
  mv "$part" "$final"
  printf '%s %s' "$ids_sha" "$(sha256sum "$final" | awk '{print $1}')" > "$ok"
  done_batches=$((done_batches + 1))
  if (( (k + 1) % 10 == 0 )); then echo "[$(date -Is)] ok $((k + 1))/$n_batches"; fi
done

[[ "$done_batches" = "$n_batches" ]] || { echo "only $done_batches/$n_batches bundles present" >&2; exit 1; }
total="$(du -cb "$BATCH_DIR"/batch_*.tar.gz | tail -1 | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID bundles=$done_batches files=$rows bundle_bytes=$total"
