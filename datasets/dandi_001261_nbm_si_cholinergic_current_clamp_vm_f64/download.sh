#!/usr/bin/env bash
# Fetch the 76 pinned whole cell NWB files (> 9 MB; 1,197,436,352 bytes) of DANDI:001261
# v0.250917.2023 (Luo et al. 2024, CC0) from their public S3 blob URLs, after re-checking the
# published version's license/access and the full asset listing against cells.tsv. Every file
# must match its pinned size and DANDI sha2-256; then every file is decoded and the
# current-clamp value policy applied (semantic validation, inventory.json).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/001261/versions/0.250917.2023"
EXPECTED_FILES=76

mkdir -p "$DOWNLOAD_DIR/metadata" "$DOWNLOAD_DIR/cells" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/cc.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 "$RECIPE_DIR/scripts/cc_selftest.py"

# Small JSON documents (version metadata ~10 KB, one listing page of 152 assets ~0.7 MB):
# refetched on every run, written atomically, must parse as JSON.
fetch_json() {
  local url="$1" out="$2"
  curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 600 -o "$out.part" "$url"
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$out.part" || die "invalid JSON from $url"
  mv -f "$out.part" "$out"
}

# 1. License, access, assets summary and the full asset listing with per-asset metadata; the
#    deterministic selection (every file > 9 MB, path order) is recomputed from the live
#    listing and must equal cells.tsv exactly.
fetch_json "$API/" "$DOWNLOAD_DIR/metadata/version.json"
fetch_json "$API/assets/?metadata=true&order=path&page=1&page_size=200" "$DOWNLOAD_DIR/metadata/assets.json"
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. Whole cell files from the public S3 blob URLs listed in each asset's contentUrl (no
#    presigned URLs). Resumable into .part files; stall-bounded, never time-bounded. Size and
#    DANDI sha2-256 must match before the rename.
fetch_blob() {
  local label="$1" url="$2" size="$3" sha="$4"
  local out="$DOWNLOAD_DIR/cells/$label.nwb" part="$DOWNLOAD_DIR/cells/$label.nwb.part"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    if [ "$(sha256sum "$out" | cut -d' ' -f1)" = "$sha" ]; then
      echo "have $label ($size bytes)"
      return 0
    fi
    echo "WARN: $label sha256 mismatch on existing file; refetching"
    rm -f "$out"
  fi
  local attempt
  for attempt in 1 2 3; do
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -sS -o "$part" "$url" < /dev/null || { echo "WARN: curl failed for $label (attempt $attempt)"; continue; }
    fi
    if [ "$(stat -c %s "$part")" != "$size" ]; then
      echo "WARN: $label size $(stat -c %s "$part") != $size (attempt $attempt)"
      continue
    fi
    if [ "$(sha256sum "$part" | cut -d' ' -f1)" != "$sha" ]; then
      echo "WARN: $label sha256 mismatch (attempt $attempt); discarding"
      rm -f "$part"
      continue
    fi
    mv -f "$part" "$out"
    echo "got $label ($size bytes)"
    return 0
  done
  die "could not fetch a valid copy of $label from $url"
}

"${TOOL[@]}" fetch-list --recipe-dir "$RECIPE_DIR" > "$DOWNLOAD_DIR/fetch_list.tsv"
[ "$(wc -l < "$DOWNLOAD_DIR/fetch_list.tsv")" = "$EXPECTED_FILES" ] || die "fetch list does not hold $EXPECTED_FILES files"
while IFS=$'\t' read -r label url size sha; do
  fetch_blob "$label" "$url" "$size" "$sha"
done < "$DOWNLOAD_DIR/fetch_list.tsv"

# 3. Semantic validation: decode every CurrentClampSeries of every file (data must be
#    contiguous unfiltered IEEE f64 LE, unit 'volts', conversion 1.0, offset 0.0), apply the
#    per-sweep value policy and whole-file regime gate, and write inventory.json. Fails if
#    fewer than 70 files / 900 sweeps survive.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
