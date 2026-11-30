#!/usr/bin/env bash
# Download metadata.csv and 80 pinned electron-density NPZ files from the
# Hugging Face dataset yjs666/CycPeptMPDB-4D-Electron-Density at revision
# 5be9883603f2fad7264db71fecca7418ec8e465d. Every file is checked for size,
# SHA-256 (metadata npz_sha256 == HF LFS oid) and NPZ/NPY structure.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_cycpeptmpdb_xtb_electron_density_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REVISION="5be9883603f2fad7264db71fecca7418ec8e465d"
BASE_URL="https://huggingface.co/datasets/yjs666/CycPeptMPDB-4D-Electron-Density/resolve/$REVISION"
METADATA_BYTES=2639909
METADATA_SHA256="ba3f8b0388f9f5be5149d0d16b31910dbd519d848482088ecce0521d9a3f748a"
SELECTION="$RECIPE_DIR/scripts/selection.tsv"
TOOL="$RECIPE_DIR/scripts/cycpept_density.py"
UA="openzl-public-datasets-cycpeptmpdb-density/1.0"

mkdir -p "$DOWNLOAD_DIR/electron_density" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

fetch() {
  # fetch <url> <dest> <expected_bytes> <expected_sha256>
  local url="$1" dest="$2" bytes="$3" sha="$4"
  if [ -s "$dest" ]; then
    if [ "$(stat -c %s "$dest")" = "$bytes" ] && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
      echo "cache_hit $(basename "$dest")"
      return 0
    fi
    echo "stale file, refetching: $dest"
    rm -f "$dest"
  fi
  if [ -s "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -gt "$bytes" ]; then
    rm -f "$dest.part"
  fi
  if [ ! -s "$dest.part" ] || [ "$(stat -c %s "$dest.part")" -lt "$bytes" ]; then
    curl --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((bytes + 1024))" --user-agent "$UA" \
      --output "$dest.part" "$url"
  fi
  local got
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$bytes" ]; then
    echo "FATAL: size mismatch for $dest: got=$got expected=$bytes" >&2
    rm -f "$dest.part"
    exit 1
  fi
  if ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
    echo "FATAL: sha256 mismatch for $dest" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
  echo "fetched $(basename "$dest") bytes=$bytes"
}

fetch "$BASE_URL/metadata.csv" "$DOWNLOAD_DIR/metadata.csv" "$METADATA_BYTES" "$METADATA_SHA256"

# The pinned list must equal the deterministic rule applied to metadata.csv.
python3 -I "$TOOL" check-selection --metadata "$DOWNLOAD_DIR/metadata.csv" --selection "$SELECTION"

count=0
total=0
while IFS=$'\t' read -r metadata_row sample_id npz_file size_bytes sha256; do
  [ "$metadata_row" = "metadata_row" ] && continue
  case "$npz_file" in
    electron_density/*.npz) ;;
    *) echo "FATAL: unexpected path $npz_file" >&2; exit 1 ;;
  esac
  dest="$DOWNLOAD_DIR/$npz_file"
  fetch "$BASE_URL/$npz_file" "$dest" "$size_bytes" "$sha256"
  python3 -I "$TOOL" check-npz "$dest" || { echo "FATAL: invalid NPZ $dest" >&2; rm -f "$dest"; exit 1; }
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$SELECTION"

if [ "$count" -ne 80 ]; then
  echo "FATAL: expected 80 NPZ files, got $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID npz_files=$count npz_bytes=$total"
