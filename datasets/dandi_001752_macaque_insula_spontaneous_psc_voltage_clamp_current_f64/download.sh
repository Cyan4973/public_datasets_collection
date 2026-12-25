#!/usr/bin/env bash
# Fetch all 84 pinned NWB files (181,662,688 bytes) of DANDI:001752 v0.260825.0222
# (Jing & Liu, macaque anterior insula PSC voltage clamp) through the DANDI asset
# download endpoint, after re-checking the published version's license/access and
# the full asset listing against assets.tsv. Every file must match its pinned size
# and DANDI sha2-256; then every file is decoded and the byte-level value policy
# applied (the 36 off-lattice sub-Mfa250904 files are expected to be excluded).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001752_macaque_insula_spontaneous_psc_voltage_clamp_current_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api/dandisets/001752/versions/0.260825.0222"

mkdir -p "$DOWNLOAD_DIR/metadata" "$DOWNLOAD_DIR/assets" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/psc.py")
die() { echo "ERROR: $*" >&2; exit 1; }

python3 "$RECIPE_DIR/scripts/psc_selftest.py"

# Small JSON documents (version metadata ~4 KB, one listing page ~262 KB):
# refetched on every run, written atomically, must parse as JSON.
fetch_json() {
  local url="$1" out="$2"
  curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 600 -o "$out.part" "$url"
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$out.part" || die "invalid JSON from $url"
  mv -f "$out.part" "$out"
}

# 1. License, access, assets summary and the full asset listing (84 assets, one
#    page) with per-asset metadata; the selection must equal assets.tsv exactly.
fetch_json "$API/" "$DOWNLOAD_DIR/metadata/version.json"
fetch_json "$API/assets/?metadata=true&order=path&page_size=1000" "$DOWNLOAD_DIR/metadata/assets.json"
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. Whole files via the DANDI asset download endpoint (redirects to the public
#    S3 blob); the public S3 blob URL from the asset's contentUrl is the fallback.
#    Resumable into .part files; stall-bounded, never time-bounded. Size and DANDI
#    sha2-256 must match before the rename.
fetch_asset() {
  local label="$1" api_url="$2" blob_url="$3" size="$4" sha="$5"
  local out="$DOWNLOAD_DIR/assets/$label.nwb" part="$DOWNLOAD_DIR/assets/$label.nwb.part"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ]; then
    if [ "$(sha256sum "$out" | cut -d' ' -f1)" = "$sha" ]; then
      echo "have $label ($size bytes)"
      return 0
    fi
    echo "WARN: $label sha256 mismatch on existing file; refetching"
    rm -f "$out"
  fi
  local attempt url
  for attempt in 1 2 3 4; do
    if [ "$attempt" -le 2 ]; then url="$api_url"; else url="$blob_url"; fi
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then rm -f "$part"; fi
    if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
      curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -sS -o "$part" "$url" < /dev/null \
        || { echo "WARN: curl failed for $label from $url (attempt $attempt)"; continue; }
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
  die "could not fetch a valid copy of $label"
}

"${TOOL[@]}" fetch-list --recipe-dir "$RECIPE_DIR" > "$DOWNLOAD_DIR/fetch_list.tsv"
[ "$(wc -l < "$DOWNLOAD_DIR/fetch_list.tsv")" = 84 ] || die "fetch list does not hold 84 files"
while IFS=$'\t' read -r label api_url blob_url size sha; do
  fetch_asset "$label" "$api_url" "$blob_url" "$size" "$sha"
done < "$DOWNLOAD_DIR/fetch_list.tsv"

# 3. Semantic validation: decode /acquisition/VoltageClampSeries/data of every file
#    (fail hard on any layout other than contiguous unfiltered IEEE f64 LE, unit
#    amperes, conversion 1.0, offset 0), apply the value policy and duplicate
#    checks, and write inventory.json.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
