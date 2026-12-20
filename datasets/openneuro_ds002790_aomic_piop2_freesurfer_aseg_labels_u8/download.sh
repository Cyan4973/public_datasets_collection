#!/usr/bin/env bash
# Fetch the pinned AOMIC-PIOP2 (OpenNeuro ds002790) FreeSurfer 6.0.1
# mri/aseg.mgz selection (46 subjects, every 5th of 226) plus each subject's
# scripts/build-stamp.txt from the public openneuro.org S3 bucket (anonymous
# HTTPS, no credentials). Every object is checked against the size and
# single-part ETag (= MD5) pinned in selection.tsv, then semantically
# validated (CC0 license, MGH header, MRI_INT type, 256^3 geometry, label
# range 0..255 and aseg vocabulary, exact FreeSurfer build stamp).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds002790_aomic_piop2_freesurfer_aseg_labels_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://s3.amazonaws.com/openneuro.org"
PREFIX="ds002790/derivatives/freesurfer/"
SELECTION="$RECIPE_DIR/selection.tsv"
SELECTION_SHA256="42fb44ec7a0721f881fd1b0ff7bba1dc0784137107731ff7a3ea373376792fb0"
EXPECTED_OBJECTS=92
EXPECTED_OBJECT_BYTES=15744733
DESCRIPTION_SHA256="aa2777dd86b7d3e6887b7aa864ac404910daa813fb35751aeebdd4e45d11abc7"
UA="openzl-public-datasets/1.0 (aomic-piop2-freesurfer-aseg)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual_sel="$(sha256sum "$SELECTION" | awk '{print $1}')"
if [[ "$actual_sel" != "$SELECTION_SHA256" ]]; then
  echo "FATAL: selection.tsv sha256 $actual_sel != pinned $SELECTION_SHA256" >&2
  exit 1
fi

# Liveness: one-byte range GET on the first pinned aseg.mgz.
first_key="$(awk -F'\t' 'NR>1 && $1=="aseg_mgz"{print $3; exit}' "$SELECTION")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_key"
echo "liveness_ok key=$first_key"

# 1. License evidence: ds002790 dataset_description.json must say CC0.
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 100000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_description.json.part" "$BASE/ds002790/dataset_description.json"
mv "$DOWNLOAD_DIR/dataset_description.json.part" "$DOWNLOAD_DIR/dataset_description.json"
python3 -I - "$DOWNLOAD_DIR/dataset_description.json" "$DESCRIPTION_SHA256" <<'PY'
import hashlib
import json
import sys

raw = open(sys.argv[1], "rb").read()
obj = json.loads(raw)
if obj.get("License") != "CC0":
    raise SystemExit(f"FATAL: expected License=CC0, found {obj.get('License')!r}")
if obj.get("Name") != "AOMIC-PIOP2":
    raise SystemExit(f"FATAL: unexpected Name {obj.get('Name')!r}")
digest = hashlib.sha256(raw).hexdigest()
if digest != sys.argv[2]:
    print(f"WARNING: dataset_description.json sha256 {digest} differs from pinned {sys.argv[2]} (license still CC0)")
print(f"dataset_description.json: License={obj['License']} Name={obj['Name']} DOI={obj.get('DatasetDOI')} sha256={digest}")
PY

# 2. Pinned objects: aseg.mgz volumes and FreeSurfer build stamps.
fetched=0
reused=0
objects=0
object_bytes=0
while IFS=$'\t' read -r kind subject key expected_size expected_md5; do
  [[ "$kind" == "kind" ]] && continue
  [[ -n "$kind" ]] || continue
  case "$kind" in
    aseg_mgz|build_stamp) ;;
    *) echo "FATAL: unknown kind $kind" >&2; exit 1 ;;
  esac
  [[ "$key" == "$PREFIX$subject/"* ]] || { echo "FATAL: unexpected key $key" >&2; exit 1; }
  url="$BASE/$key"
  target="$DOWNLOAD_DIR/freesurfer/${key#"$PREFIX"}"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]] \
    && [[ "$(stat -c %s "$target")" == "$expected_size" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" == "$expected_md5" ]]; then
    reused=$((reused + 1))
  else
    rm -f "$target"
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
      --user-agent "$UA" --output "$target.part" "$url"
    actual_size="$(stat -c %s "$target.part")"
    actual_md5="$(md5sum "$target.part" | awk '{print $1}')"
    if [[ "$actual_size" != "$expected_size" || "$actual_md5" != "$expected_md5" ]]; then
      rm -f "$target.part"
      echo "FATAL: $key size=$actual_size md5=$actual_md5 expected size=$expected_size md5=$expected_md5" >&2
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
  fi
  objects=$((objects + 1))
  object_bytes=$((object_bytes + expected_size))
  if (( objects % 20 == 0 )); then
    echo "progress objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
  fi
done < "$SELECTION"

if [[ "$objects" -ne "$EXPECTED_OBJECTS" || "$object_bytes" -ne "$EXPECTED_OBJECT_BYTES" ]]; then
  echo "FATAL: selection realization mismatch objects=$objects bytes=$object_bytes" \
    "expected objects=$EXPECTED_OBJECTS bytes=$EXPECTED_OBJECT_BYTES" >&2
  exit 1
fi

# 3. Semantic validation: MGH v1 header, 256^3, 1 frame, MRI_INT, goodRAS,
#    1 mm conform, every label in 0..255 and in the aseg vocabulary, required
#    structures present, exact FreeSurfer v6.0.1 build stamp.
python3 -I "$RECIPE_DIR/scripts/mgz_aseg.py" check-downloads \
  --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
