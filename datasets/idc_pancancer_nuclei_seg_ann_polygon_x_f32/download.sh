#!/usr/bin/env bash
# Fetch the pinned Pan-Cancer-Nuclei-Seg DICOM ANN objects (one per TCGA
# diagnostic slide, listed in slides.tsv) anonymously from the NCI Imaging Data
# Commons open bucket, plus the pinned IDC analysis_results_index release asset
# that carries the CC BY 4.0 license statement. Every object is size- and
# SHA-256-checked and then fully decoded and semantically validated.
#
# Lattice policy: the recipe keeps only objects whose every coordinate is an
# integer pixel. A structurally valid object that holds any off-lattice value
# (e.g. one rescaled segmentation tile on a 0.1-px lattice) is EXCLUDED as a
# whole: its bytes are deleted and a record is written to excluded/<slide>.txt.
# Values are never filtered. Any other validation failure is fatal.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_pancancer_nuclei_seg_ann_polygon_x_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SLIDES_TSV="$RECIPE_DIR/slides.tsv"
BUCKET_URL="https://idc-open-data.s3.amazonaws.com"
ARI_URL="https://github.com/ImagingDataCommons/idc-index-data/releases/download/26.0.0/analysis_results_index.parquet"
ARI_BYTES=29538
ARI_SHA256="e940008f2063537f93e1f3ca81b2a078601f210e4347d128123503bbd2443e7e"
EXPECTED_OBJECTS=36
EXPECTED_TOTAL_BYTES=573230652
MIN_ACCEPTED=36
EXCLUDED_DIR="$DOWNLOAD_DIR/excluded"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR" "$EXCLUDED_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/ann_dicom.py" selftest

fetch() {  # url dest expected_bytes expected_sha256
  local url="$1" dest="$2" bytes="$3" sha="$4"
  # An object quarantined by an earlier run is re-checked instead of refetched.
  if [ -f "$dest.invalid" ] && [ ! -f "$dest.part" ]; then
    mv "$dest.invalid" "$dest.part"
  fi
  if [ -f "$dest" ]; then
    if [ "$(stat -c %s "$dest")" = "$bytes" ] && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
      echo "cache_hit $(basename "$dest")"
      return 0
    fi
    echo "stale $(basename "$dest"); refetching"
    rm -f "$dest"
  fi
  if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -gt "$bytes" ]; then
    rm -f "$dest.part"
  fi
  if [ ! -f "$dest.part" ] || [ "$(stat -c %s "$dest.part")" != "$bytes" ]; then
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --silent --show-error \
      --output "$dest.part" "$url"
  fi
  local got
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$bytes" ]; then
    echo "FATAL: $(basename "$dest") size $got != $bytes" >&2
    rm -f "$dest.part"
    exit 1
  fi
  if ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
    echo "FATAL: $(basename "$dest") SHA-256 mismatch (expected $sha)" >&2
    rm -f "$dest.part"
    exit 1
  fi
}

# License evidence: IDC analysis_results_index (release 26.0.0), row
# pan_cancer_nuclei_seg_dicom -> license_short_name 'CC BY 4.0'.
fetch "$ARI_URL" "$DOWNLOAD_DIR/analysis_results_index.parquet" "$ARI_BYTES" "$ARI_SHA256"
[ -f "$DOWNLOAD_DIR/analysis_results_index.parquet.part" ] && \
  mv "$DOWNLOAD_DIR/analysis_results_index.parquet.part" "$DOWNLOAD_DIR/analysis_results_index.parquet"
head -c 4 "$DOWNLOAD_DIR/analysis_results_index.parquet" | grep -q PAR1 || { echo "FATAL: license index is not parquet" >&2; exit 1; }

header="$(head -n 1 "$SLIDES_TSV")"
if [ "$header" != "$(printf 'collection\tslide_id\tcrdc_series_uuid\tobject_key\tsize_bytes\tsha256\ts3_etag\tsm_series_uid\tmatrix_columns\tmatrix_rows\tpixel_spacing_mm')" ]; then
  echo "FATAL: unexpected slides.tsv header" >&2
  exit 1
fi

count=0
total=0
accepted=0
excluded=0
while IFS=$'\t' read -r collection slide uuid key size sha etag sm_uid cols rows spacing; do
  [ "$collection" = "collection" ] && continue
  case "$key" in "$uuid"/*.dcm) ;; *) echo "FATAL: key $key not under series prefix $uuid" >&2; exit 1 ;; esac
  dest="$DOWNLOAD_DIR/$slide.dcm"
  count=$((count + 1))
  total=$((total + size))
  record="$EXCLUDED_DIR/$slide.txt"
  if [ -f "$record" ] && grep -q "^sha256=$sha\$" "$record"; then
    echo "excluded_cached $collection $slide ($(grep '^reason=' "$record" | head -n 1))"
    excluded=$((excluded + 1))
    continue
  fi
  fetch "$BUCKET_URL/$key" "$dest" "$size" "$sha"
  if [ -f "$dest.part" ]; then
    # Semantic validation of the complete object before accepting it.
    rc=0
    reason="$(python3 -I "$RECIPE_DIR/scripts/ann_dicom.py" validate "$dest.part" \
      --slide "$slide" --sm-series "$sm_uid" --columns "$cols" --rows "$rows" 2>&1)" || rc=$?
    echo "$reason"
    if [ "$rc" = 3 ]; then
      printf 'slide=%s\ncollection=%s\nobject_key=%s\nsha256=%s\nreason=%s\n' \
        "$slide" "$collection" "$key" "$sha" "${reason#OFF_LATTICE * }" > "$record"
      rm -f "$dest.part"
      echo "excluded $collection $slide (off integer lattice)"
      excluded=$((excluded + 1))
      continue
    elif [ "$rc" != 0 ]; then
      echo "FATAL: $slide failed semantic validation" >&2
      mv "$dest.part" "$dest.invalid"
      exit 1
    fi
    mv "$dest.part" "$dest"
    echo "fetched $collection $slide bytes=$size"
  fi
  accepted=$((accepted + 1))
done < "$SLIDES_TSV"

if [ "$count" != "$EXPECTED_OBJECTS" ] || [ "$total" != "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: objects=$count bytes=$total, expected $EXPECTED_OBJECTS / $EXPECTED_TOTAL_BYTES" >&2
  exit 1
fi
if [ "$accepted" -lt "$MIN_ACCEPTED" ]; then
  echo "FATAL: only $accepted objects on the integer lattice (need >= $MIN_ACCEPTED); excluded=$excluded" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID candidates=$count candidate_bytes=$total accepted=$accepted excluded=$excluded"
