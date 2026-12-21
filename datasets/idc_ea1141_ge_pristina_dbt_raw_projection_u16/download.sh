#!/usr/bin/env bash
# Fetch the 56 pinned EA1141 GE Senographe Pristina 3D_PROJ DICOM projections
# from the public AWS Open Data idc-open-data bucket (anonymous HTTPS), after
# re-checking the CC BY 4.0 license and series identity on the IDC v3 SQL API.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_ea1141_ge_pristina_dbt_raw_projection_u16"
PINS="$RECIPE_DIR/pinned_projections.tsv"
PINS_SHA256="371d4c31b12134e12bca0d062faa177fe00d990414585426670e309c47c96623"
SQL_URL="https://api.imaging.datacommons.cancer.gov/v3/sql"
S3="https://idc-open-data.s3.amazonaws.com"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
IMAGE_DIR="$DOWNLOAD_DIR/images"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/dbt_dicom.py"

mkdir -p "$IMAGE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual_pins_sha="$(sha256sum "$PINS" | cut -d' ' -f1)"
if [[ "$actual_pins_sha" != "$PINS_SHA256" ]]; then
  echo "FATAL: pinned_projections.tsv SHA-256 $actual_pins_sha != $PINS_SHA256" >&2
  exit 1
fi
python3 -I "$TOOL" selftest

# 1. License and identity re-check (one small read-only SQL query, ~60 KB).
SERIES_JSON="$DOWNLOAD_DIR/idc_series.json"
SQL='SELECT PatientID, StudyInstanceUID, SeriesInstanceUID, instanceCount, crdc_series_uuid, license_short_name, source_DOI, collection_id, Manufacturer, ManufacturerModelName, SeriesDescription FROM index WHERE collection_id='"'"'ea1141'"'"' AND ManufacturerModelName='"'"'Senographe Pristina'"'"' AND SeriesDescription='"'"'3D_PROJ'"'"' ORDER BY SeriesInstanceUID'
printf '{"sql": "%s"}' "$SQL" | curl --fail --silent --show-error --location --retry 5 --retry-delay 5 \
  --max-time 180 -X POST -H 'Content-Type: application/json' --data-binary @- \
  --output "$SERIES_JSON.part" "$SQL_URL"
mv "$SERIES_JSON.part" "$SERIES_JSON"
python3 -I - "$SERIES_JSON" "$PINS" <<'PY'
import csv
import json
import sys

payload = json.load(open(sys.argv[1], encoding="utf-8"))
rows = {row["SeriesInstanceUID"]: row for row in payload["rows"]}
if payload.get("truncated") or len(rows) != 177:
    raise SystemExit(f"FATAL: IDC listing returned {len(rows)} 3D_PROJ Pristina series (expected 177)")
with open(sys.argv[2], encoding="utf-8", newline="") as handle:
    pins = list(csv.DictReader(handle, delimiter="\t"))
for pin in pins:
    row = rows.get(pin["series_instance_uid"])
    if row is None:
        raise SystemExit(f"FATAL: pinned series {pin['series_instance_uid']} no longer listed")
    expected = {
        "PatientID": pin["patient_id"],
        "StudyInstanceUID": pin["study_instance_uid"],
        "crdc_series_uuid": pin["crdc_series_uuid"],
        "license_short_name": "CC BY 4.0",
        "source_DOI": "10.7937/2bas-hr33",
        "collection_id": "ea1141",
        "Manufacturer": "GE HEALTHCARE",
        "ManufacturerModelName": "Senographe Pristina",
        "SeriesDescription": "3D_PROJ",
        "instanceCount": 9,
    }
    for key, value in expected.items():
        if row[key] != value:
            raise SystemExit(f"FATAL: series {pin['series_instance_uid']} {key}={row[key]!r}, expected {value!r}")
    if not pin["s3_key"].startswith(pin["crdc_series_uuid"] + "/"):
        raise SystemExit("FATAL: pinned S3 key is outside its series prefix")
print(f"license_check=ok pinned_series={len(pins)} license=CC-BY-4.0 doi=10.7937/2bas-hr33")
PY

# 2. Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2{print $9}' "$PINS")"
code="$(curl --silent --location --max-time 60 --range 0-0 --output /dev/null --write-out '%{http_code}' "$S3/$first_key")"
if [[ "$code" != "206" && "$code" != "200" ]]; then
  echo "FATAL: idc-open-data liveness probe returned HTTP $code" >&2
  exit 1
fi

# 3. Fetch each pinned DICOM object (resumable, stall-bounded), validate, rename.
fetched=0
cached=0
while IFS=$'\t' read -r ordinal _round _pick _patient _study _series sop _uuid key size md5 _rest; do
  [[ "$ordinal" == "ordinal" ]] && continue
  name="$(printf '%02d' "$ordinal")_${sop}.dcm"
  dest="$IMAGE_DIR/$name"
  if [[ -s "$dest" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if [[ "$(stat -c %s "$dest")" == "$size" ]] && python3 -I "$TOOL" validate --pins "$PINS" --ordinal "$ordinal" --file "$dest" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $name failed validation; refetching"
    rm -f "$dest"
  fi
  curl --fail --silent --show-error --location -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --output "$dest.part" "$S3/$key"
  got="$(stat -c %s "$dest.part")"
  if [[ "$got" != "$size" ]]; then
    echo "FATAL: $name size $got != pinned $size" >&2
    rm -f "$dest.part"
    exit 1
  fi
  got_md5="$(md5sum "$dest.part" | cut -d' ' -f1)"
  if [[ "$got_md5" != "$md5" ]]; then
    echo "FATAL: $name MD5 $got_md5 != pinned S3 ETag $md5" >&2
    rm -f "$dest.part"
    exit 1
  fi
  python3 -I "$TOOL" validate --pins "$PINS" --ordinal "$ordinal" --file "$dest.part"
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
done < "$PINS"

# 4. Inventory: exact file set and SHA-256 of every accepted object.
python3 -I - "$PINS" "$DOWNLOAD_DIR" "$DATASET_ID" <<'PY'
import csv
import hashlib
import json
from pathlib import Path
import sys

pins_path, download_dir, dataset_id = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
with pins_path.open(encoding="utf-8", newline="") as handle:
    pins = list(csv.DictReader(handle, delimiter="\t"))
images = download_dir / "images"
expected = {f"{int(pin['ordinal']):02d}_{pin['sop_instance_uid']}.dcm": pin for pin in pins}
present = {path.name for path in images.iterdir() if path.suffix == ".dcm"}
if present != set(expected):
    raise SystemExit(f"FATAL: image set differs: extra={sorted(present - set(expected))} missing={sorted(set(expected) - present)}")
records = []
for name in sorted(expected):
    data = (images / name).read_bytes()
    records.append({"bytes": len(data), "file": name, "md5": hashlib.md5(data).hexdigest(),
                    "s3_key": expected[name]["s3_key"], "sha256": hashlib.sha256(data).hexdigest()})
    if records[-1]["md5"] != expected[name]["md5"]:
        raise SystemExit(f"FATAL: {name} MD5 changed")
inventory = {"dataset_id": dataset_id, "files": len(records), "total_bytes": sum(r["bytes"] for r in records), "records": records}
(download_dir / "download_inventory.json").write_text(json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8")
print(f"inventory=ok files={inventory['files']} total_bytes={inventory['total_bytes']}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID fetched=$fetched cached=$cached"
