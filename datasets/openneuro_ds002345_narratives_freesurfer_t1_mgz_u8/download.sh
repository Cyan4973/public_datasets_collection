#!/usr/bin/env bash
# Fetch the pinned Narratives (OpenNeuro ds002345) FreeSurfer 7.3.2 mri/T1.mgz
# selection from the public openneuro-derivatives S3 bucket (anonymous HTTPS,
# no credentials, no special request headers), plus per-subject build stamps and
# raw BIDS T1w sidecars (scanner model) as homogeneity evidence. Every object
# is checked against the size and single-part ETag (= MD5) pinned in
# selection.tsv, then semantically validated (MGH header, geometry, type,
# voxel size, intensity statistics).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="openneuro_ds002345_narratives_freesurfer_t1_mgz_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DERIV_BASE="https://openneuro-derivatives.s3.amazonaws.com"
RAW_BASE="https://s3.amazonaws.com/openneuro.org"
DERIV_PREFIX="fmriprep/ds002345-fmriprep/sourcedata/freesurfer/"
RAW_PREFIX="ds002345/"
SELECTION="$RECIPE_DIR/selection.tsv"
EXPECTED_OBJECTS=150
EXPECTED_OBJECT_BYTES=246930364
DERIV_DESCRIPTION_SHA256="51de87fca8b8513db75bd560c312e5bc9f77e7bc924eec9624a2c4603eb819a4"
RAW_DESCRIPTION_SHA256="29e53aa3f8697324ae49643b336ad34b805ad9f764cc64f49d544a876ac9d6e5"
UA="openzl-public-datasets/1.0 (narratives-freesurfer-t1)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Liveness: one-byte range GET on the first pinned T1.mgz.
first_key="$(awk -F'\t' 'NR>1 && $1=="t1_mgz"{print $3; exit}' "$SELECTION")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$DERIV_BASE/$first_key"
echo "liveness_ok key=$first_key"

# 1. License evidence: CC0 on both the fMRIPrep derivative dataset and the raw
#    Narratives dataset it was generated from.
fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
    --max-time 120 --max-filesize 100000 --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
}
fetch_small "$DERIV_BASE/fmriprep/ds002345-fmriprep/dataset_description.json" \
  "$DOWNLOAD_DIR/deriv_dataset_description.json"
fetch_small "$RAW_BASE/ds002345/dataset_description.json" \
  "$DOWNLOAD_DIR/raw_dataset_description.json"
python3 - "$DOWNLOAD_DIR" "$DERIV_DESCRIPTION_SHA256" "$RAW_DESCRIPTION_SHA256" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
checks = [
    ("deriv_dataset_description.json", sys.argv[2], "ds002345-fmriprep"),
    ("raw_dataset_description.json", sys.argv[3], "Narratives"),
]
for name, pinned, expected_name in checks:
    raw = (root / name).read_bytes()
    obj = json.loads(raw)
    if obj.get("License") != "CC0":
        raise SystemExit(f"FATAL: {name}: expected License=CC0, found {obj.get('License')!r}")
    if obj.get("Name") != expected_name:
        raise SystemExit(f"FATAL: {name}: unexpected Name {obj.get('Name')!r}")
    digest = hashlib.sha256(raw).hexdigest()
    if digest != pinned:
        print(f"WARNING: {name} sha256 {digest} differs from pinned {pinned} (license still CC0)")
    print(f"{name}: License={obj['License']} Name={obj['Name']} sha256={digest}")
deriv = json.loads((root / "deriv_dataset_description.json").read_bytes())
tools = {g.get("Name"): g.get("Version") for g in deriv.get("GeneratedBy", [])}
if tools.get("fMRIPrep") != "23.2.0":
    raise SystemExit(f"FATAL: derivative GeneratedBy {tools} is not fMRIPrep 23.2.0")
PY

# 2. Pinned objects: T1.mgz volumes, FreeSurfer build stamps, raw T1w sidecars.
fetched=0
reused=0
objects=0
object_bytes=0
while IFS=$'\t' read -r kind _subject key expected_size expected_md5; do
  [[ "$kind" == "kind" ]] && continue
  [[ -n "$kind" ]] || continue
  case "$kind" in
    t1_mgz|build_stamp)
      [[ "$key" == "$DERIV_PREFIX"* ]] || { echo "FATAL: unexpected key $key" >&2; exit 1; }
      url="$DERIV_BASE/$key"; target="$DOWNLOAD_DIR/freesurfer/${key#"$DERIV_PREFIX"}" ;;
    raw_t1w_json)
      [[ "$key" == "$RAW_PREFIX"* ]] || { echo "FATAL: unexpected key $key" >&2; exit 1; }
      url="$RAW_BASE/$key"; target="$DOWNLOAD_DIR/raw/${key#"$RAW_PREFIX"}" ;;
    *) echo "FATAL: unknown kind $kind" >&2; exit 1 ;;
  esac
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" ]] \
    && [[ "$(stat -c %s "$target")" == "$expected_size" ]] \
    && [[ "$(md5sum "$target" | awk '{print $1}')" == "$expected_md5" ]]; then
    reused=$((reused + 1))
  else
    rm -f "$target"
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize 30000000 \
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
  if (( objects % 30 == 0 )); then
    echo "progress objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
  fi
done < "$SELECTION"

if [[ "$objects" -ne "$EXPECTED_OBJECTS" || "$object_bytes" -ne "$EXPECTED_OBJECT_BYTES" ]]; then
  echo "FATAL: selection realization mismatch objects=$objects bytes=$object_bytes" \
    "expected objects=$EXPECTED_OBJECTS bytes=$EXPECTED_OBJECT_BYTES" >&2
  exit 1
fi

# 3. Semantic validation: MGH v1 header, 256^3, 1 frame, UCHAR, goodRAS,
#    0.859375 mm conform, non-degenerate intensities, exact FreeSurfer 7.3.2
#    build stamp, Siemens Skyra raw acquisition.
python3 "$RECIPE_DIR/scripts/mgz_t1.py" check-downloads \
  --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done objects=$objects fetched=$fetched reused=$reused bytes=$object_bytes"
