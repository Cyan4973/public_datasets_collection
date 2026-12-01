#!/usr/bin/env bash
# Fetch the 866 trial NWB files (268,161,831 bytes) of the published DANDI:001851
# version 0.260521.0237, pinned in assets.tsv (asset id, blob id, size,
# sha2-256). The 797 companion .mp4 videos (~34.5 GB) are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_001851_fly_freeflight_wing_body_kinematics_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
META_DIR="$DOWNLOAD_DIR/metadata"
NWB_DIR="$DOWNLOAD_DIR/nwb"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API_ROOT="https://api.dandiarchive.org/api"
API="$API_ROOT/dandisets/001851/versions/0.260521.0237"

mkdir -p "$META_DIR" "$NWB_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 "$RECIPE_DIR/scripts/fly.py")

die() { echo "ERROR: $*" >&2; exit 1; }

python3 "$RECIPE_DIR/scripts/selftest.py"

# 1. Small metadata, re-fetched on every run: license/access/citation of the
#    published version and the full 1663-asset listing (two pages), which must
#    list exactly the 866 pinned .nwb assets (id, blob, size, path).
fetch_small() {
  local url="$1" out="$2" max="$3"
  curl -fsSL --retry 5 --retry-delay 3 --max-time 120 -o "$out.part" "$url"
  local size
  size=$(stat -c %s "$out.part")
  { [ "$size" -gt 0 ] && [ "$size" -le "$max" ]; } || die "unexpected size $size for $url"
  mv "$out.part" "$out"
}
fetch_small "$API/" "$META_DIR/dandiset_version.json" 1000000
fetch_small "$API/assets/?order=path&page=1&page_size=1000" "$META_DIR/assets_page1.json" 5000000
fetch_small "$API/assets/?order=path&page=2&page_size=1000" "$META_DIR/assets_page2.json" 5000000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 2. The NWB files. Primary URL: the DANDI asset download endpoint (302 to a
#    6-hour signed S3 URL, hence -L); fallback: the public S3 blob URL listed in
#    the asset's contentUrl. Each file must match its pinned size, sha2-256 and
#    the HDF5 signature before it is renamed into place.
check_file() {
  local path="$1" size="$2" sha="$3"
  [ -f "$path" ] || return 1
  [ "$(stat -c %s "$path")" = "$size" ] || return 1
  [ "$(head -c 8 "$path" | od -An -tx1 | tr -d ' \n')" = "894844460d0a1a0a" ] || return 1
  [ "$(sha256sum "$path" | cut -d' ' -f1)" = "$sha" ] || return 1
}

fetch_nwb() {
  local asset_id="$1" blob="$2" size="$3" sha="$4"
  local out="$NWB_DIR/$asset_id.nwb" part="$NWB_DIR/$asset_id.nwb.part"
  local blob_url="https://dandiarchive.s3.amazonaws.com/blobs/${blob:0:3}/${blob:3:3}/$blob"
  local attempt url have
  for attempt in 1 2 3 4; do
    if [ "$attempt" -le 2 ]; then url="$API_ROOT/assets/$asset_id/download/"; else url="$blob_url"; fi
    have=0
    [ -f "$part" ] && have=$(stat -c %s "$part")
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      curl -fsSL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        -o "$part" "$url" || { echo "curl failed attempt=$attempt asset=$asset_id"; continue; }
    fi
    if check_file "$part" "$size" "$sha"; then
      mv "$part" "$out"
      return 0
    fi
    echo "invalid payload attempt=$attempt asset=$asset_id; refetching from scratch"
    rm -f "$part"
  done
  die "could not fetch a valid copy of asset $asset_id"
}

fetched=0
kept=0
while IFS=$'\t' read -r order asset_id blob size sha _etag path; do
  [ "$order" != "order" ] || continue
  if check_file "$NWB_DIR/$asset_id.nwb" "$size" "$sha"; then
    kept=$((kept + 1))
    continue
  fi
  rm -f "$NWB_DIR/$asset_id.nwb"
  fetch_nwb "$asset_id" "$blob" "$size" "$sha"
  fetched=$((fetched + 1))
  if [ $((fetched % 100)) = 0 ]; then echo "[$(date -Is)] fetched=$fetched last=$order $path"; fi
done < "$RECIPE_DIR/assets.tsv"
echo "nwb files fetched=$fetched already_valid=$kept"

count=$(find "$NWB_DIR" -maxdepth 1 -type f -name '*.nwb' | wc -l)
[ "$count" = 866 ] || die "expected 866 NWB files, found $count"
stray=$(find "$NWB_DIR" -maxdepth 1 -type f ! -name '*.nwb' | wc -l)
[ "$stray" = 0 ] || die "unexpected partial or stray files in $NWB_DIR"
bytes=$(find "$NWB_DIR" -maxdepth 1 -type f -name '*.nwb' -printf '%s\n' | awk '{s+=$1} END {print s}')
[ "$bytes" = 268161831 ] || die "NWB total $bytes != 268161831"

# 3. Semantic validation: decode every trial (structure, units, descriptions,
#    channel set, deflate chunks, shared 1/8000 s timestamps) and apply the
#    value policy; writes inventory.tsv with the per-trial frame counts.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
