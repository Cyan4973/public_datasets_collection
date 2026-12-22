#!/usr/bin/env bash
# Fetch the pinned QTAB (OpenNeuro ds004146) ses-01 MP2RAGE UNI selection
# (20 evenly spaced eligible subjects of 411) from the public openneuro.org
# S3 bucket (anonymous HTTPS, no credentials): each subject's
# sub-XXXX_ses-01_UNIT1.nii.gz and its BIDS JSON sidecar, plus the CC0
# dataset_description.json. Every object is checked against the size and
# single-part ETag (= MD5) pinned in selection.tsv, then semantically
# validated (CC0 license, sidecar scanner/protocol, NIfTI-1 header
# 192x300x320 float32 0.8 mm, slope 1/0 and intercept 0, every voxel an
# exact integer in 0..4095).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds004146_qtab_mp2rage_uni_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://s3.amazonaws.com/openneuro.org"
PREFIX="ds004146/"
SELECTION="$RECIPE_DIR/selection.tsv"
SELECTION_SHA256="3d98eb50edde5ddea0e6cdc3be6dad75ed97fca660e80896a5d5170b514a5b0e"
EXPECTED_OBJECTS=40
EXPECTED_OBJECT_BYTES=537729554
DESCRIPTION_SHA256="08a0a8ee25a9c90ce0a1a871c9c01799c55524a9a1a54e70b66abb1ec7be31fe"
UA="openzl-public-datasets/1.0 (qtab-mp2rage-uni)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual_sel="$(sha256sum "$SELECTION" | awk '{print $1}')"
if [[ "$actual_sel" != "$SELECTION_SHA256" ]]; then
  echo "FATAL: selection.tsv sha256 $actual_sel != pinned $SELECTION_SHA256" >&2
  exit 1
fi

# Liveness: one-byte range GET on the first pinned volume.
first_key="$(awk -F'\t' 'NR>1 && $1=="unit1_nii"{print $3; exit}' "$SELECTION")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE/$first_key"
echo "liveness_ok key=$first_key"

# 1. License evidence: ds004146 dataset_description.json must say CC0.
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 100000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/dataset_description.json.part" "$BASE/${PREFIX}dataset_description.json"
mv "$DOWNLOAD_DIR/dataset_description.json.part" "$DOWNLOAD_DIR/dataset_description.json"
python3 -I - "$DOWNLOAD_DIR/dataset_description.json" "$DESCRIPTION_SHA256" <<'PY'
import hashlib
import json
import sys

raw = open(sys.argv[1], "rb").read()
obj = json.loads(raw)
if obj.get("License") != "CC0":
    raise SystemExit(f"FATAL: expected License=CC0, found {obj.get('License')!r}")
if obj.get("Name") != "Queensland Twin Adolescent Brain (QTAB)":
    raise SystemExit(f"FATAL: unexpected Name {obj.get('Name')!r}")
digest = hashlib.sha256(raw).hexdigest()
if digest != sys.argv[2]:
    print(f"WARNING: dataset_description.json sha256 {digest} differs from pinned {sys.argv[2]} (license still CC0)")
print(f"dataset_description.json: License={obj['License']} Name={obj['Name']} DOI={obj.get('DatasetDOI')} sha256={digest}")
PY

# 2. Pinned objects: UNIT1 volumes and their JSON sidecars.
fetched=0
reused=0
objects=0
object_bytes=0
while IFS=$'\t' read -r kind subject key expected_size expected_md5; do
  [[ "$kind" == "kind" ]] && continue
  [[ -n "$kind" ]] || continue
  case "$kind" in
    unit1_nii) max_size=40000000 ;;
    unit1_json) max_size=100000 ;;
    *) echo "FATAL: unknown kind $kind" >&2; exit 1 ;;
  esac
  [[ "$key" == "$PREFIX$subject/ses-01/anat/${subject}_ses-01_UNIT1."* ]] \
    || { echo "FATAL: unexpected key $key" >&2; exit 1; }
  target="$DOWNLOAD_DIR/$key"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]] \
    && [[ "$(stat -c %s "$target")" == "$expected_size" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" == "$expected_md5" ]]; then
    reused=$((reused + 1))
  else
    rm -f "$target"
    # Resume a partial .part unless it is already longer than the pinned size.
    if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") > expected_size )); then
      rm -f "$target.part"
    fi
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$max_size" \
      --user-agent "$UA" --output "$target.part" "$BASE/$key"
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
  if (( objects % 8 == 0 )); then
    echo "progress objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
  fi
done < "$SELECTION"

if [[ "$objects" -ne "$EXPECTED_OBJECTS" || "$object_bytes" -ne "$EXPECTED_OBJECT_BYTES" ]]; then
  echo "FATAL: selection realization mismatch objects=$objects bytes=$object_bytes" \
    "expected objects=$EXPECTED_OBJECTS bytes=$EXPECTED_OBJECT_BYTES" >&2
  exit 1
fi

# 3. Semantic validation: sidecar scanner/protocol, NIfTI-1 header, exact
#    integer 0..4095 voxels, fill/degeneracy policy.
python3 -I "$RECIPE_DIR/scripts/qtab_uni.py" check-downloads \
  --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
