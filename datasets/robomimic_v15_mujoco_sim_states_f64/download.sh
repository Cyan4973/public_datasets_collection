#!/usr/bin/env bash
# Fetch the seven pinned robomimic v1.5 human-demonstration files
# (v1.5/{lift,can,square}/{ph,mh}/demo_v15.hdf5 and v1.5/tool_hang/ph/demo_v15.hdf5)
# from the robomimic Hugging Face dataset repo at a pinned commit, plus the
# license evidence (HF dataset card and API record at that commit, robomimic
# GitHub LICENSE at a pinned commit). MG (machine-generated), paired,
# transport and low_dim_* files are NOT fetched.
# Every HDF5 file must match its pinned size and sha256 (= HF LFS oid) and pass
# semantic validation (env_args env_name/env_version/robots, demo count,
# every states dataset f64 LE contiguous unfiltered (T, D), T == num_samples ==
# actions rows, sum T == /data total) before it is moved into place.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="robomimic_v15_mujoco_sim_states_f64"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dest=$DL_DIR"

HF_REV="74fa018461f479cd9fd15b924a16103012096203"
HF_BASE="https://huggingface.co/datasets/robomimic/robomimic_datasets"
GH_COMMIT="d309eaecc18acf4152a830a895a6984b8ac71b05"
README_SHA256="e09a24720408bac08425dbaa0b7b55615e4440f1af0a61133303e4b5d5d6b09a"
LICENSE_SHA256="7cdbfab482b23a4d925d59ff169ab0bc5f8c97ceb0db79f9fd5bf46ef8aa1556"
TOOL="$RECIPE_DIR/scripts/robomimic_states.py"
CURL=(curl -fL --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120 -sS)

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. License evidence (small files; bounded with --max-time).
"${CURL[@]}" --max-time 120 -o "$DL_DIR/docs/hf_README.md" "$HF_BASE/raw/$HF_REV/README.md"
"${CURL[@]}" --max-time 120 -o "$DL_DIR/docs/hf_api_revision.json" \
  "https://huggingface.co/api/datasets/robomimic/robomimic_datasets/revision/$HF_REV"
"${CURL[@]}" --max-time 120 -o "$DL_DIR/docs/robomimic_LICENSE" \
  "https://raw.githubusercontent.com/ARISE-Initiative/robomimic/$GH_COMMIT/LICENSE"
[ "$(sha256sum "$DL_DIR/docs/hf_README.md" | cut -d' ' -f1)" = "$README_SHA256" ] \
  || { echo "HF dataset card sha256 mismatch" >&2; exit 1; }
[ "$(sha256sum "$DL_DIR/docs/robomimic_LICENSE" | cut -d' ' -f1)" = "$LICENSE_SHA256" ] \
  || { echo "robomimic LICENSE sha256 mismatch" >&2; exit 1; }
python3 -I "$TOOL" license --readme "$DL_DIR/docs/hf_README.md" --api "$DL_DIR/docs/hf_api_revision.json" \
  --github-license "$DL_DIR/docs/robomimic_LICENSE" --revision "$HF_REV"

# 2. The seven demo_v15.hdf5 files (resumable).
n=0
while IFS=$'\t' read -r key relpath size sha _series _split _env _dim _ndemos; do
  dest="$DL_DIR/${key}_demo_v15.hdf5"
  if [ "$(file_size "$dest")" -ne "$size" ]; then
    rm -f "$dest"
    part="$dest.part"
    have="$(file_size "$part")"
    if [ "$have" -gt "$size" ]; then
      echo "$key: partial file larger than pinned size; restarting" >&2
      rm -f "$part"; have=0
    fi
    if [ "$have" -lt "$size" ]; then
      echo "[$(date -Is)] fetching $relpath ($size bytes, have $have)"
      "${CURL[@]}" -C - -o "$part" "$HF_BASE/resolve/$HF_REV/$relpath"
    fi
    got="$(file_size "$part")"
    if [ "$got" -ne "$size" ]; then
      echo "$key: size $got != pinned $size" >&2
      exit 1
    fi
    actual="$(sha256sum "$part" | cut -d' ' -f1)"
    if [ "$actual" != "$sha" ]; then
      echo "$key: sha256 $actual != pinned $sha" >&2
      mv -f "$part" "$dest.rejected"
      exit 1
    fi
    if ! python3 -I "$TOOL" validate --file "$part" --key "$key" --files-tsv "$RECIPE_DIR/files.tsv"; then
      mv -f "$part" "$dest.rejected"
      exit 1
    fi
    mv -f "$part" "$dest"
  else
    actual="$(sha256sum "$dest" | cut -d' ' -f1)"
    [ "$actual" = "$sha" ] || { echo "$key: existing file sha256 $actual != pinned $sha" >&2; mv -f "$dest" "$dest.rejected"; exit 1; }
    python3 -I "$TOOL" validate --file "$dest" --key "$key" --files-tsv "$RECIPE_DIR/files.tsv"
  fi
  n=$((n + 1))
done < <(tail -n +2 "$RECIPE_DIR/files.tsv")

[ "$n" -eq 7 ] || { echo "validated $n files, expected 7" >&2; exit 1; }
(cd "$DL_DIR" && sha256sum ./*_demo_v15.hdf5 > SHA256SUMS)
echo "total HDF5 bytes: $(cat "$DL_DIR"/*_demo_v15.hdf5 | wc -c)"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n"
