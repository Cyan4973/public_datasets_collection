#!/usr/bin/env bash
# Fetch the 1936 pinned TCGA-SBU-TIL-Maps Inception-V4 2022 FRACTIONAL
# (probability) DICOM Segmentation objects from the public AWS Open Data
# idc-open-data bucket (anonymous HTTPS), after re-checking the CC BY 4.0
# license, the population and the identity of every pinned series on the
# anonymous IDC v3 SQL API.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_tcga_sbu_til_inceptionv4_fractional_probability_map_u8"
PINS="$RECIPE_DIR/sources.tsv"
PINS_SHA256="87bd3962b63215f735c546c7ea201867d220d6d0c396e3d2fcdc4be0a1b87252"
SQL_URL="https://api.imaging.datacommons.cancer.gov/v3/sql"
S3="https://idc-open-data.s3.amazonaws.com"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
OBJECT_DIR="$DOWNLOAD_DIR/objects"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/til_seg.py"
JOBS="${DOWNLOAD_JOBS:-8}"

mkdir -p "$OBJECT_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT jobs=$JOBS"

actual_pins_sha="$(sha256sum "$PINS" | cut -d' ' -f1)"
if [[ "$actual_pins_sha" != "$PINS_SHA256" ]]; then
  echo "FATAL: sources.tsv SHA-256 $actual_pins_sha != $PINS_SHA256" >&2
  exit 1
fi
python3 -I "$TOOL" selftest

# 1. License, population and identity re-check (small read-only SQL queries).
sql() {  # $1 = query, $2 = output file
  python3 -I -c 'import json,sys; print(json.dumps({"sql": sys.argv[1]}))' "$1" \
    | curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 \
        -X POST -H 'Content-Type: application/json' --data-binary @- --output "$2.part" "$SQL_URL"
  mv "$2.part" "$2"
}
WHERE="FROM seg_index s JOIN index i ON s.SeriesInstanceUID = i.SeriesInstanceUID WHERE i.analysis_result_id = 'tcga_sbu_til_maps' AND s.SegmentationType = 'FRACTIONAL' AND s.AlgorithmName = 'Stony Brook TIL Segmentation Inception-V4 2022' AND i.series_size_MB >= 0.032"
COLS="i.crdc_series_uuid, i.SeriesInstanceUID, i.collection_id, i.PatientID, i.series_size_MB, i.license_short_name, i.TransferSyntaxUID, i.instanceCount, i.SOPClassUID, i.source_DOI"
sql "SELECT analysis_result_id, source_DOI, license_url, license_short_name FROM analysis_results_index WHERE analysis_result_id = 'tcga_sbu_til_maps'" "$DOWNLOAD_DIR/idc_analysis_result.json"
sql "SELECT $COLS $WHERE ORDER BY i.crdc_series_uuid LIMIT 5000 OFFSET 0" "$DOWNLOAD_DIR/idc_population_page0.json"
sql "SELECT $COLS $WHERE ORDER BY i.crdc_series_uuid LIMIT 5000 OFFSET 5000" "$DOWNLOAD_DIR/idc_population_page1.json"
python3 -I - "$DOWNLOAD_DIR" "$PINS" <<'PY'
import csv
import json
from pathlib import Path
import sys

download_dir, pins_path = Path(sys.argv[1]), Path(sys.argv[2])
ar = json.loads((download_dir / "idc_analysis_result.json").read_text())["rows"]
if len(ar) != 1 or ar[0]["license_short_name"] != "CC BY 4.0" \
        or ar[0]["license_url"] != "https://creativecommons.org/licenses/by/4.0/" \
        or ar[0]["source_DOI"] != "10.5281/zenodo.16966285":
    raise SystemExit(f"FATAL: analysis_results_index license/DOI changed: {ar}")
rows = []
for page in ("idc_population_page0.json", "idc_population_page1.json"):
    payload = json.loads((download_dir / page).read_text())
    if payload.get("truncated"):
        raise SystemExit(f"FATAL: {page} truncated")
    rows.extend(payload["rows"])
uuids = [r["crdc_series_uuid"] for r in rows]
if len(rows) != 7742 or uuids != sorted(uuids) or len(set(uuids)) != len(uuids):
    raise SystemExit(f"FATAL: population is {len(rows)} rows (expected 7742, ordered, unique); IDC release changed")
with pins_path.open(encoding="utf-8", newline="") as handle:
    pins = list(csv.DictReader(handle, delimiter="\t"))
for pin in pins:
    rank = int(pin["rank_in_population"])
    if rank % 4 or rows[rank]["crdc_series_uuid"] != pin["crdc_series_uuid"]:
        raise SystemExit(f"FATAL: population rank {rank} is no longer pinned series {pin['crdc_series_uuid']}")
    row = rows[rank]
    expected = {"SeriesInstanceUID": pin["series_instance_uid"], "collection_id": pin["collection_id"],
                "PatientID": pin["patient_id"], "license_short_name": "CC BY 4.0",
                "TransferSyntaxUID": "1.2.840.10008.1.2.1", "instanceCount": 1,
                "SOPClassUID": "1.2.840.10008.5.1.4.1.1.66.4", "source_DOI": "10.5281/zenodo.16966285"}
    for key, value in expected.items():
        if row[key] != value:
            raise SystemExit(f"FATAL: series {pin['crdc_series_uuid']} {key}={row[key]!r}, expected {value!r}")
print(f"license_check=ok population={len(rows)} pinned={len(pins)} license=CC-BY-4.0 doi=10.5281/zenodo.16966285")
PY

# 2. Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2{print $7}' "$PINS")"
code="$(curl --silent --location --max-time 60 --range 0-0 --output /dev/null --write-out '%{http_code}' "$S3/$first_key")"
if [[ "$code" != "206" && "$code" != "200" ]]; then
  echo "FATAL: idc-open-data liveness probe returned HTTP $code" >&2
  exit 1
fi

# 3. Fetch each pinned object (resumable, stall-bounded, parallel); exact size
#    and MD5 (= pinned S3 ETag) before the rename.
fetch_one() {
  local name="$1" key="$2" size="$3" md5="$4"
  local dest="$OBJECT_DIR/$name"
  if [[ -s "$dest" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if [[ "$(stat -c %s "$dest")" == "$size" && "$(md5sum "$dest" | cut -d' ' -f1)" == "$md5" ]]; then
      return 0
    fi
    echo "cached $name failed size/MD5; refetching"
    rm -f "$dest"
  fi
  if [[ -f "$dest.part" && "$(stat -c %s "$dest.part")" -ge "$size" ]]; then
    rm -f "$dest.part"
  fi
  curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --output "$dest.part" "$S3/$key"
  local got
  got="$(stat -c %s "$dest.part")"
  if [[ "$got" != "$size" ]]; then
    echo "FATAL: $name size $got != pinned $size" >&2
    rm -f "$dest.part"
    return 1
  fi
  if [[ "$(md5sum "$dest.part" | cut -d' ' -f1)" != "$md5" ]]; then
    echo "FATAL: $name MD5 != pinned S3 ETag $md5" >&2
    rm -f "$dest.part"
    return 1
  fi
  mv "$dest.part" "$dest"
}
export -f fetch_one
export OBJECT_DIR S3
awk -F'\t' 'NR>1 {printf "%04d_%s.dcm %s %s %s\n", $1, $6, $7, $8, $9}' "$PINS" \
  | xargs -P "$JOBS" -n 4 bash -c 'fetch_one "$@"' _

# 4. Regime check of every object (FRACTIONAL / PROBABILITY / max 255 / 8-bit /
#    one frame / 0.05 mm / Pixel Data = Rows*Columns) and the inventory.
python3 -I "$TOOL" validate-all --pins "$PINS" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
