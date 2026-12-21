#!/usr/bin/env bash
# Fetch the pinned full-resolution stored DICOM frames listed in frames.tsv
# (HTAN-HMS t-CyCIF whole-slide channel instances, NCI Imaging Data Commons,
# AWS Open Data bucket idc-open-data, anonymous HTTPS), plus small IDC API
# license evidence.
#
# Per instance (112 = 16 slides x 7 channels): a 32 KiB header range GET whose
# HTTP 206 Content-Range total and ETag must equal the pinned object size and
# S3 ETag, then a full header parse (SOPInstanceUID, PatientID, optical path
# identifier/description, RareCyte, VOLUME\NONE, TILED_FULL, 1024x1024, 16/16
# bits unsigned, explicit VR LE, PixelData offset and length = frames x 2 MiB).
# Per frame (160): one byte-range GET of exactly 2,097,152 bytes at
# PixelData + k * 2 MiB, rejected unless it is a non-degenerate uint16 frame.
# The SHA-256 of each accepted frame is recorded in frames.sha256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="idc_htan_hms_tcycif_rarecyte_channel_frames_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
FRAMES_TSV="$RECIPE_DIR/frames.tsv"
BUCKET_URL="https://idc-open-data.s3.amazonaws.com"
IDC_API="https://api.imaging.datacommons.cancer.gov/v3"
HEADER_BYTES=32768
FRAME_BYTES=2097152
EXPECTED_FRAMES=160
EXPECTED_INSTANCES=112
PY="python3 -I $RECIPE_DIR/scripts/recipe.py"
CURL_OPTS=(-fsS --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --speed-limit 1024 --speed-time 120)

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/license" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$RECIPE_DIR/scripts/dicom_sm.py" selftest
$PY check-tsv "$FRAMES_TSV"

# --- License evidence (small API responses) -------------------------------
curl "${CURL_OPTS[@]}" --max-time 300 -o "$DOWNLOAD_DIR/license/htan_hms_collection.json" "$IDC_API/collections/htan_hms"
series_list="$(tail -n +2 "$FRAMES_TSV" | cut -f3 | sort -u | sed "s/.*/'&'/" | paste -sd, -)"
python3 -I -c 'import json,sys; print(json.dumps({"sql": sys.argv[1]}))' \
  "SELECT crdc_series_uuid, collection_id, Modality, Manufacturer, license_short_name, source_DOI FROM index WHERE crdc_series_uuid IN ($series_list) ORDER BY crdc_series_uuid" \
  > "$DOWNLOAD_DIR/license/htan_hms_sm_license_query.json"
curl "${CURL_OPTS[@]}" --max-time 300 -X POST -H 'Content-Type: application/json' \
  --data @"$DOWNLOAD_DIR/license/htan_hms_sm_license_query.json" \
  -o "$DOWNLOAD_DIR/license/htan_hms_sm_license_result.json" "$IDC_API/sql"
python3 -I - "$DOWNLOAD_DIR/license" <<'PYEOF'
import json, sys
d = sys.argv[1]
coll = json.load(open(d + "/htan_hms_collection.json"))
lic = coll.get("licenses")
if coll.get("collection_id") != "htan_hms" or not lic or {x["license_short_name"] for x in lic} != {"CC BY 4.0"}:
    sys.exit("FATAL: htan_hms collection licenses are not exclusively CC BY 4.0: %r" % (lic,))
res = json.load(open(d + "/htan_hms_sm_license_result.json"))
rows = res.get("rows") or []
if len(rows) != 16 or any(r["license_short_name"] != "CC BY 4.0" or r["collection_id"] != "htan_hms"
                          or r["Modality"] != "SM" or r["Manufacturer"] != "RareCyte" for r in rows):
    sys.exit("FATAL: per-series license check failed: %r" % (res,))
print("license ok: htan_hms CC BY 4.0 (collection: %r; 16/16 pinned SM series CC BY 4.0, source_DOI %s)"
      % (lic, sorted({r["source_DOI"] for r in rows})))
PYEOF

# --- Instance headers ------------------------------------------------------
n_inst=0
while IFS=$'\t' read -r series_uuid inst_uuid; do
  n_inst=$((n_inst + 1))
  hdr="$DOWNLOAD_DIR/headers/$inst_uuid.hdr"
  http="$DOWNLOAD_DIR/headers/$inst_uuid.http"
  if [ -f "$hdr" ] && [ -f "$http" ] && $PY check-header "$FRAMES_TSV" "$inst_uuid" "$hdr" "$http" >/dev/null 2>&1; then
    echo "cache_hit header $inst_uuid"
    continue
  fi
  rm -f "$hdr" "$http"
  curl "${CURL_OPTS[@]}" --max-time 300 --max-filesize "$HEADER_BYTES" -r "0-$((HEADER_BYTES - 1))" \
    -D "$http.part" -o "$hdr.part" "$BUCKET_URL/$series_uuid/$inst_uuid.dcm"
  if [ "$(stat -c %s "$hdr.part")" != "$HEADER_BYTES" ]; then
    echo "FATAL: header $inst_uuid has $(stat -c %s "$hdr.part") bytes" >&2
    exit 1
  fi
  if ! $PY check-header "$FRAMES_TSV" "$inst_uuid" "$hdr.part" "$http.part"; then
    echo "FATAL: header $inst_uuid failed validation" >&2
    mv "$hdr.part" "$hdr.invalid"; mv "$http.part" "$http.invalid"
    exit 1
  fi
  mv "$hdr.part" "$hdr"; mv "$http.part" "$http"
done < <(tail -n +2 "$FRAMES_TSV" | cut -f3,4 | sort -u)
if [ "$n_inst" != "$EXPECTED_INSTANCES" ]; then
  echo "FATAL: $n_inst instances, expected $EXPECTED_INSTANCES" >&2
  exit 1
fi

# --- Frames ----------------------------------------------------------------
SUMS="$DOWNLOAD_DIR/frames.sha256"
: > "$SUMS.part"
n_frames=0
total=0
while IFS=$'\t' read -r series_id patient series_uuid inst_uuid sop opid marker slug size etag off nf cols rows trow tcol k start end; do
  [ "$series_id" = "series_id" ] && continue
  n_frames=$((n_frames + 1))
  mkdir -p "$DOWNLOAD_DIR/frames/$series_id"
  name="$(printf '%s_%s_k%04d_r%02dc%02d.u16' "$patient" "$slug" "$k" "$trow" "$tcol")"
  rel="frames/$series_id/$name"
  dest="$DOWNLOAD_DIR/$rel"
  if [ "$((end - start + 1))" != "$FRAME_BYTES" ]; then
    echo "FATAL: $name byte range is not one frame" >&2
    exit 1
  fi
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$FRAME_BYTES" ] && $PY check-frame "$FRAMES_TSV" "$dest" >/dev/null 2>&1; then
    echo "cache_hit $rel"
  else
    rm -f "$dest" "$dest.part"
    curl "${CURL_OPTS[@]}" --max-time 1800 --max-filesize "$FRAME_BYTES" -r "$start-$end" \
      -o "$dest.part" "$BUCKET_URL/$series_uuid/$inst_uuid.dcm"
    got="$(stat -c %s "$dest.part")"
    if [ "$got" != "$FRAME_BYTES" ]; then
      echo "FATAL: $rel has $got bytes, expected $FRAME_BYTES" >&2
      rm -f "$dest.part"
      exit 1
    fi
    if ! $PY check-frame "$FRAMES_TSV" "$dest.part"; then
      echo "FATAL: $rel failed semantic validation" >&2
      mv "$dest.part" "$dest.invalid"
      exit 1
    fi
    mv "$dest.part" "$dest"
    echo "fetched $rel ($marker, $patient, frame $k)"
  fi
  printf '%s  %s\n' "$(sha256sum "$dest" | cut -d' ' -f1)" "$rel" >> "$SUMS.part"
  total=$((total + FRAME_BYTES))
done < "$FRAMES_TSV"
if [ "$n_frames" != "$EXPECTED_FRAMES" ]; then
  echo "FATAL: $n_frames frames, expected $EXPECTED_FRAMES" >&2
  exit 1
fi
mv "$SUMS.part" "$SUMS"
echo "[$(date -Is)] download done dataset=$DATASET_ID instances=$n_inst frames=$n_frames frame_bytes=$total"
