#!/usr/bin/env bash
# Fetch the pinned AOMIC-PIOP1 FreeSurfer white-surface selection from the
# public OpenNeuro S3 bucket (anonymous HTTPS), validating every object by size,
# MD5 (single-part S3 ETag pinned in selection.tsv) and FreeSurfer triangle
# surface structure (magic, header, Euler, closed oriented manifold up to a recorded small defect tolerance).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds002785_aomic_freesurfer_white_faces_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.amazonaws.com/openneuro.org"
KEY_PREFIX="ds002785/derivatives/freesurfer/"
SELECTION="$RECIPE_DIR/selection.tsv"
EXPECTED_SELECTION_SHA256="d22717338fb9e951a4b068ba880f990bc155972b00395041ff60b3eb841889fe"
EXPECTED_OBJECTS=180
EXPECTED_OBJECT_BYTES=604503390
UA="openzl-public-datasets/1.0 (aomic-piop1-white-faces)"

mkdir -p "$DOWNLOAD_DIR/freesurfer" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

actual_sel="$(sha256sum "$SELECTION" | awk '{print $1}')"
if [[ "$actual_sel" != "$EXPECTED_SELECTION_SHA256" ]]; then
  echo "FATAL: selection.tsv sha256 $actual_sel != pinned $EXPECTED_SELECTION_SHA256" >&2
  exit 1
fi

# Liveness: one-byte range GET on the first pinned surface.
first_key="$(awk -F'\t' 'NR>1 && $1=="white_lh"{print $3; exit}' "$SELECTION")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE_URL/$first_key"
echo "liveness_ok key=$first_key"

# 1. Dataset description: explicit CC0 license for the whole ds002785 dataset.
DESCRIPTION="$DOWNLOAD_DIR/dataset_description.json"
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 100000 --user-agent "$UA" \
  --output "$DESCRIPTION.part" "$BASE_URL/ds002785/dataset_description.json"
mv "$DESCRIPTION.part" "$DESCRIPTION"
python3 -I - "$DESCRIPTION" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

raw = Path(sys.argv[1]).read_bytes()
obj = json.loads(raw)
if obj.get("License") != "CC0":
    raise SystemExit(f"FATAL: expected License=CC0, found {obj.get('License')!r}")
if obj.get("Name") != "AOMIC-PIOP1":
    raise SystemExit(f"FATAL: unexpected dataset name {obj.get('Name')!r}")
print(f"license={obj['License']} name={obj['Name']} doi={obj.get('DatasetDOI')} "
      f"sha256={hashlib.sha256(raw).hexdigest()}")
PY

# 2. Pinned objects: 120 ?h.white surfaces + 60 FreeSurfer build stamps.
fetched=0
reused=0
objects=0
object_bytes=0
while IFS=$'\t' read -r kind _subject key expected_size expected_md5 _nv _nf; do
  [[ "$kind" == "kind" ]] && continue
  [[ -n "$kind" ]] || continue
  case "$kind" in white_lh|white_rh|build_stamp) ;; *) echo "FATAL: unexpected kind $kind" >&2; exit 1 ;; esac
  [[ "$key" == "$KEY_PREFIX"* ]] || { echo "FATAL: unexpected key $key" >&2; exit 1; }
  rel="${key#"$KEY_PREFIX"}"
  target="$DOWNLOAD_DIR/freesurfer/$rel"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]] \
    && [[ "$(stat -c %s "$target")" == "$expected_size" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" == "$expected_md5" ]]; then
    reused=$((reused + 1))
  else
    rm -f "$target"
    if [[ -f "$target.part" ]] && (( $(stat -c %s "$target.part") > expected_size )); then
      rm -f "$target.part"
    fi
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 20000000 \
      --user-agent "$UA" --output "$target.part" "$BASE_URL/$key"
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
  if (( objects % 30 == 0 )); then
    echo "progress objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
  fi
done < "$SELECTION"

if [[ "$objects" -ne "$EXPECTED_OBJECTS" || "$object_bytes" -ne "$EXPECTED_OBJECT_BYTES" ]]; then
  echo "FATAL: selection realization mismatch objects=$objects bytes=$object_bytes" \
    "expected objects=$EXPECTED_OBJECTS bytes=$EXPECTED_OBJECT_BYTES" >&2
  exit 1
fi

# 3. Semantic validation: surface magic/header/Euler/closed oriented manifold up to a recorded small defect tolerance,
#    every vertex referenced, distinct topologies, exact v6.0.1 build stamps.
python3 -I "$RECIPE_DIR/scripts/fs_surface.py" check-downloads \
  --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
