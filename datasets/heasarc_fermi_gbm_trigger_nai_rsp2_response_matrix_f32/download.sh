#!/usr/bin/env bash
# Fetch the pinned Fermi GBM trigger CSPEC NaI-n0 time-sequenced response files
# (glg_cspec_n0_bn*_vNN.rsp2, listed in sources.tsv) from the anonymous
# nasa-heasarc S3 mirror of the HEASARC archive.
#
# Resumable and stall-bounded (curl -C - with --speed-limit/--speed-time, no
# hard --max-time). Each file lands in <name>.part and is renamed only after
# its exact size, FITS magic, MD5 (= pinned single-part S3 ETag), optional
# pinned SHA-256, full HDU walk (DRM_NUM SPECRESP MATRIX HDUs of 140x128 with
# consistent heap descriptors) and pinned DRM_NUM all validate.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_fermi_gbm_trigger_nai_rsp2_response_matrix_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
VALIDATE="$RECIPE_DIR/scripts/validate_download.py"
BASE_URL="https://nasa-heasarc.s3.amazonaws.com"
UA="openzl-public-datasets-gbm-rsp2/1.0"
LICENSE_URL="https://science.data.nasa.gov/about/license"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$VALIDATE" inventory "$SOURCES"

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -A "$UA" -r 0-0 -o /dev/null "$BASE_URL/$first_key"
echo "liveness=ok key=$first_key"

# Provenance: the NASA Science Data license page. Soft: a fetch failure only
# warns, but a fetched page that no longer states the CC0 sentence is fatal.
lic="$DOWNLOAD_DIR/nasa_science_data_license.html"
if curl -fsSL --retry 3 --retry-delay 5 --max-time 120 -A "$UA" -o "$lic.part" "$LICENSE_URL"; then
  mv "$lic.part" "$lic"
  if ! sed -e 's/<[^>]*>/ /g' "$lic" | tr -s ' \n\t' ' ' | grep -q "calibration, and auxiliary data are licensed as Creative Commons Zero"; then
    echo "FATAL: NASA science data license page no longer states the CC0 grant for NASA-led mission data" >&2
    exit 1
  fi
  echo "license=ok sha256=$(sha256sum "$lic" | awk '{print $1}')"
else
  rm -f "$lic.part"
  echo "WARN: could not fetch NASA science data license page (provenance only)"
fi

fetched=0
cached=0
while IFS=$'\t' read -r trigger key bytes etag drm_num creator last_modified target shift <&3; do
  [[ "$trigger" == "trigger" ]] && continue
  name="$(basename "$key")"
  target_path="$DOWNLOAD_DIR/$name"
  if [[ -f "$target_path" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if python3 -I -B "$VALIDATE" file "$SOURCES" "$trigger" "$target_path" >/dev/null; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $name failed validation; refetching from scratch"
    rm -f "$target_path.part"
  fi
  rm -f "$target_path"
  part="$target_path.part"
  if [[ -f "$part" ]]; then
    have="$(stat -c %s "$part")"
    if (( have > bytes )); then
      echo "discarding oversized partial $name ($have > $bytes)"
      rm -f "$part"
    fi
  fi
  attempt=0
  until [[ -f "$part" && "$(stat -c %s "$part")" -eq "$bytes" ]] || curl -fL -C - --no-progress-meter --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((bytes + 1)) \
      -A "$UA" -o "$part" "$BASE_URL/$key"; do
    attempt=$((attempt + 1))
    if (( attempt >= 3 )); then
      echo "FATAL: curl failed repeatedly for $key" >&2
      exit 1
    fi
    if [[ -f "$part" && "$(stat -c %s "$part")" -ge "$bytes" ]]; then
      break
    fi
    echo "retrying (resume) $name attempt=$attempt"
    sleep 10
  done
  if ! python3 -I -B "$VALIDATE" file "$SOURCES" "$trigger" "$part"; then
    echo "FATAL: downloaded payload failed validation; removing $part" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target_path"
  fetched=$((fetched + 1))
done 3< "$SOURCES"
echo "fetched=$fetched cached=$cached"

python3 -I -B "$VALIDATE" summary "$SOURCES" "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
