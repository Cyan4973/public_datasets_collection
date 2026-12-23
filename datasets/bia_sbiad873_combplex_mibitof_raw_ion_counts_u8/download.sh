#!/usr/bin/env bash
# Fetch the 322 pinned single-antibody raw MIBI-TOF TIFFs of BioImage Archive
# S-BIAD873 (CombPlex_data/MIBI_compression_experiment/Raw/<FOV>/<channel>.tiff,
# 2,097,422 bytes each, 675,369,884 bytes in total) plus the study JSON (licence
# evidence) and File List.json (selection evidence).
#
# The EBI FTP host sits behind a proxy that refuses about half of all CONNECTs
# with 503 (curl exit 56). To keep the number of tunnels low, files are fetched
# in batches through one curl invocation per batch (curl reuses the connection),
# every request retries, transfers are stall-bounded (never --max-time), and
# partial files resume with -C -. Each file is validated (exact size, TIFF IFD,
# SHA-256 pin when present, degeneracy) before it is moved into place; invalid
# files are discarded and re-fetched on the next pass.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="bia_sbiad873_combplex_mibitof_raw_ion_counts_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/combplex_mibi.py"
UA="openzl-public-datasets-acquisition/1.0"
STUDY_URL="https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD873"
FILELIST_URL="https://www.ebi.ac.uk/biostudies/files/S-BIAD873/File%20List.json"
BATCH=20
MAX_PASSES=12

mkdir -p "$DOWNLOAD_DIR/raw" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

read -r FILE_SIZE _STRIP_OFF _STRIP_BYTES EXPECTED < <(python3 -I "$PY" constants)
if [[ "$FILE_SIZE $EXPECTED" != "2097422 322" ]]; then
  echo "ERROR: unexpected constants from $PY" >&2
  exit 1
fi

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

# fetch_meta URL TARGET VALIDATOR: small JSON fetch, retried until non-empty and valid.
fetch_meta() {
  local url="$1" target="$2" check="$3" attempt
  for attempt in 1 2 3 4 5 6 7 8; do
    rm -f "$target.part"
    if curl --fail --silent --show-error --location --retry 10 --retry-delay 20 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 20000000 --user-agent "$UA" \
        --output "$target.part" "$url" \
       && [[ -s "$target.part" ]] && python3 -I "$PY" "$check" "$target.part"; then
      mv "$target.part" "$target"
      return 0
    fi
    echo "metadata fetch $(basename "$target") attempt $attempt failed; sleeping"
    sleep $((attempt * 15))
  done
  echo "ERROR: could not fetch a valid $(basename "$target")" >&2
  exit 1
}

fetch_meta "$STUDY_URL" "$DOWNLOAD_DIR/S-BIAD873_study.json" check-license
fetch_meta "$FILELIST_URL" "$DOWNLOAD_DIR/S-BIAD873_File_List.json" check-filelist

mapfile -t PINS < <(python3 -I "$PY" pins)
if (( ${#PINS[@]} != EXPECTED )); then
  echo "ERROR: pin table yielded ${#PINS[@]} rows, expected $EXPECTED" >&2
  exit 1
fi

# validate_local REL LOCAL: move LOCAL.part into place if valid; returns 0 if LOCAL is valid.
# Files validated earlier in this run are remembered in VALIDATED.
declare -A VALIDATED=()
validate_local() {
  local rel="$1" target="$2"
  [[ -n "${VALIDATED[$target]:-}" && -f "$target" ]] && return 0
  if [[ -f "$target" ]]; then
    if python3 -I "$PY" check-tiff "$target" "$rel" >/dev/null 2>&1; then VALIDATED[$target]=1; return 0; fi
    echo "discarding invalid local file $target"
    rm -f "$target"
  fi
  if [[ -f "$target.part" ]] && [[ "$(file_size "$target.part")" -ge "$FILE_SIZE" ]]; then
    if python3 -I "$PY" check-tiff "$target.part" "$rel"; then
      mv "$target.part" "$target"
      VALIDATED[$target]=1
      return 0
    fi
    echo "discarding invalid transfer $target.part"
    rm -f "$target.part"
  fi
  return 1
}

for pass in $(seq 1 "$MAX_PASSES"); do
  missing=()
  for line in "${PINS[@]}"; do
    IFS=$'\t' read -r rel url lrel <<< "$line"
    target="$DOWNLOAD_DIR/$lrel"
    mkdir -p "$(dirname "$target")"
    validate_local "$rel" "$target" || missing+=("$line")
  done
  echo "[$(date -Is)] pass $pass: ${#missing[@]} of ${#PINS[@]} files still missing"
  (( ${#missing[@]} == 0 )) && break
  if (( pass == MAX_PASSES )); then
    echo "ERROR: ${#missing[@]} files still missing after $MAX_PASSES passes" >&2
    exit 1
  fi
  (( pass > 1 )) && sleep 30
  for ((i = 0; i < ${#missing[@]}; i += BATCH)); do
    cfg="$DOWNLOAD_DIR/batch.curlrc"
    : > "$cfg"
    for line in "${missing[@]:i:BATCH}"; do
      IFS=$'\t' read -r rel url lrel <<< "$line"
      target="$DOWNLOAD_DIR/$lrel"
      if [[ "$(file_size "$target.part")" -gt "$FILE_SIZE" ]]; then rm -f "$target.part"; fi
      printf 'url = "%s"\noutput = "%s"\n' "$url" "$target.part" >> "$cfg"
    done
    echo "[$(date -Is)] batch $((i / BATCH + 1)): $(( ${#missing[@]} - i < BATCH ? ${#missing[@]} - i : BATCH )) files"
    curl --fail --silent --show-error --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$FILE_SIZE" \
      --user-agent "$UA" --config "$cfg" || echo "curl batch exited $? (files are re-checked next pass)"
    rm -f "$cfg"
    for line in "${missing[@]:i:BATCH}"; do
      IFS=$'\t' read -r rel url lrel <<< "$line"
      validate_local "$rel" "$DOWNLOAD_DIR/$lrel" >/dev/null || true
    done
  done
done

python3 -I "$PY" inventory --download-dir "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
