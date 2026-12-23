#!/usr/bin/env bash
# Fetch the 78 pinned HTAN-WUSTL Imaging Mass Cytometry 'Histone H3' channel
# instances listed in instances.tsv (whole DICOM objects, 0.01-3.6 MB each,
# 90,265,594 bytes total) from the NCI Imaging Data Commons AWS Open Data
# bucket (anonymous HTTPS), plus small IDC API license evidence.
#
# Every object must match its pinned size and MD5 (= its single-part S3 ETag),
# parse as an explicit-VR-LE single-frame uint16 MONOCHROME2 PixelMed IMC
# instance with optical path 45 'Histone H3', OW PixelData of exactly
# 2*Rows*Columns bytes followed only by trailing padding, and hold a
# non-degenerate image; otherwise the run fails.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_htan_wustl_imc_marker_ion_counts_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TSV="$RECIPE_DIR/instances.tsv"
BUCKET_URL="https://idc-open-data.s3.amazonaws.com"
IDC_API="https://api.imaging.datacommons.cancer.gov/v3"
EXPECTED_INSTANCES=78
EXPECTED_BYTES=90265594
PY="python3 -I $RECIPE_DIR/scripts/recipe.py"
CURL_OPTS=(-fsSL --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --speed-limit 1024 --speed-time 120)

mkdir -p "$DOWNLOAD_DIR/instances" "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/dicom_imc.py" selftest
$PY check-tsv "$TSV"

# --- License evidence (small API responses) -------------------------------
curl "${CURL_OPTS[@]}" --max-time 300 -o "$DOWNLOAD_DIR/license/htan_wustl_collection.json" "$IDC_API/collections/htan_wustl"
series_list="$(tail -n +2 "$TSV" | cut -f4 | sort -u | sed "s/.*/'&'/" | paste -sd, -)"
python3 -I -c 'import json,sys; print(json.dumps({"sql": sys.argv[1]}))' \
  "SELECT crdc_series_uuid, collection_id, Modality, SeriesDescription, license_short_name, source_DOI FROM index WHERE crdc_series_uuid IN ($series_list) ORDER BY crdc_series_uuid" \
  > "$DOWNLOAD_DIR/license/imc_series_license_query.json"
curl "${CURL_OPTS[@]}" --max-time 300 -X POST -H 'Content-Type: application/json' \
  --data @"$DOWNLOAD_DIR/license/imc_series_license_query.json" \
  -o "$DOWNLOAD_DIR/license/imc_series_license_result.json" "$IDC_API/sql"
python3 -I - "$DOWNLOAD_DIR/license" "$EXPECTED_INSTANCES" <<'PYEOF'
import json, sys
d, n = sys.argv[1], int(sys.argv[2])
coll = json.load(open(d + "/htan_wustl_collection.json"))
lic = coll.get("licenses")
if coll.get("collection_id") != "htan_wustl" or not lic or {x["license_short_name"] for x in lic} != {"CC BY 4.0"}:
    sys.exit("FATAL: htan_wustl collection licenses are not exclusively CC BY 4.0: %r" % (lic,))
res = json.load(open(d + "/imc_series_license_result.json"))
rows = res.get("rows") or []
if len(rows) != n or any(r["license_short_name"] != "CC BY 4.0" or r["collection_id"] != "htan_wustl"
                         or r["Modality"] != "SM" or r["SeriesDescription"] != "IMC" for r in rows):
    sys.exit("FATAL: per-series license check failed: %r" % (res,))
print("license ok: htan_wustl CC BY 4.0 (collection: %r; %d/%d pinned IMC series CC BY 4.0, source_DOI %s)"
      % (lic, len(rows), n, sorted({r["source_DOI"] for r in rows})))
PYEOF

# --- Instances ---------------------------------------------------------------
n=0
total=0
while IFS=$'\t' read -r roi patient panel series_uuid inst_uuid series_uid sop opid marker rows cols size etag off; do
  [ "$roi" = "roi" ] && continue
  n=$((n + 1))
  dest="$DOWNLOAD_DIR/instances/$inst_uuid.dcm"
  if [ -f "$dest" ] && $PY check-object "$TSV" "$dest" >/dev/null 2>&1; then
    echo "cache_hit roi=$roi $inst_uuid"
    rm -f "$dest.part"
  else
    rm -f "$dest"
    part="$dest.part"
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -ge "$size" ]; then
      rm -f "$part"  # complete-but-invalid or oversized leftover: refetch
    fi
    curl "${CURL_OPTS[@]}" -C - --max-filesize "$((size + 1))" -o "$part" "$BUCKET_URL/$series_uuid/$inst_uuid.dcm"
    if ! $PY check-object "$TSV" "$part"; then
      echo "FATAL: roi=$roi $inst_uuid failed validation" >&2
      mv "$part" "$dest.invalid"
      exit 1
    fi
    mv "$part" "$dest"
    echo "fetched roi=$roi $inst_uuid ($rows x $cols, $size bytes)"
  fi
  total=$((total + size))
done < "$TSV"
if [ "$n" != "$EXPECTED_INSTANCES" ] || [ "$total" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: $n instances / $total bytes, expected $EXPECTED_INSTANCES / $EXPECTED_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID instances=$n bytes=$total"
