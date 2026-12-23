#!/usr/bin/env bash
# Range-fetch from the single 8-bit serial-sectioning OCT OME-TIFF of DANDI:000026
# (asset b686f4c2-..., sub-I46 BrocaAreaS01, 986,902,655 bytes) only:
#   - TIFF header bytes 0-7 and the 130,047-byte OME-XML tail (layout check),
#   - for each selected z-plane k in 0,4,...,556 (140 planes) the exact block
#     [8 + k*1573800, 8 + (k+1)*1573800 - 1] = IFD k + its tag values + the
#     1230x1271 uint8 plane (1,573,800 bytes each, 220,332,000 bytes total).
# Every request goes to https://api.dandiarchive.org/api/assets/<id>/download/
# with -L (the presigned S3 URL expires and is never cached); every 206 must
# carry Content-Range START-END/986902655 and the pinned DANDI etag.
# Never fetches the whole file, other planes, or any other (uint16/32-bit) OCT volume.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dandi_000026_broca_sectioning_oct_enface_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
API="https://api.dandiarchive.org/api"
ASSET_ID="b686f4c2-fee7-447c-b86e-35059795522c"
SIDECAR_ID="61ea8f8f-5e54-4781-b5a2-96a3d0e0b831"
ASSET_URL="$API/assets/$ASSET_ID/download/"
TOTAL=986902655
ETAG="07ad1d5b5b1da2e64e34c6a3ae2c51ea-15"
TAIL_START=986772608
EXPECTED_PLANES=140
EXPECTED_BLOCK_BYTES=220332000

mkdir -p "$DOWNLOAD_DIR/metadata" "$DOWNLOAD_DIR/container" "$DOWNLOAD_DIR/planes" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# shellcheck source=scripts/range_lib.sh
source "$RECIPE_DIR/scripts/range_lib.sh"
export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I "$RECIPE_DIR/scripts/oct_tiff.py")

python3 -I "$RECIPE_DIR/scripts/selftest.py"

# 1. Live license / access / asset identity (draft-only dandiset: the asset
#    itself is content-addressed and pinned by size, sha2-256 and etag).
fetch_small "$API/dandisets/000026/versions/draft/" "$DOWNLOAD_DIR/metadata/dandiset_draft.json" 5000000
fetch_small "$API/assets/$ASSET_ID/" "$DOWNLOAD_DIR/metadata/asset_tiff.json" 1000000
fetch_small "$API/assets/$SIDECAR_ID/" "$DOWNLOAD_DIR/metadata/asset_sidecar.json" 1000000
fetch_small "$API/assets/$SIDECAR_ID/download/" "$DOWNLOAD_DIR/metadata/sidecar.json" 10000
"${TOOL[@]}" check-metadata --download-dir "$DOWNLOAD_DIR"

# 2. Container layout: header and OME-XML tail (SizeX/Y/Z, uint8, z -> IFD map).
fetch_range "$ASSET_URL" 0 7 "$DOWNLOAD_DIR/container/header_0_7.bin" "$TOTAL" "$ETAG"
fetch_range "$ASSET_URL" "$TAIL_START" $((TOTAL - 1)) "$DOWNLOAD_DIR/container/ome_xml_tail.bin" "$TOTAL" "$ETAG"
"${TOOL[@]}" check-container --download-dir "$DOWNLOAD_DIR"

# 3. One exact range per selected plane block.
n=0
while IFS=$'\t' read -r k start end; do
  fetch_range "$ASSET_URL" "$start" "$end" "$DOWNLOAD_DIR/planes/$(printf 'ifd_%03d.bin' "$k")" "$TOTAL" "$ETAG"
  n=$((n + 1))
done < <("${TOOL[@]}" ranges)
echo "plane blocks fetched=$n"
[ "$n" = "$EXPECTED_PLANES" ] || die "fetched $n plane blocks, expected $EXPECTED_PLANES"

# 4. Semantic validation of every block: full IFD walk (tags, contiguous
#    1230-byte strips at 10478 + k*1573800, next-IFD pointer), 46-code
#    lattice, the degeneracy rule and plane_sha256.tsv pins. A failing block is renamed *.rejected.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"
planes="$(tail -n +2 "$DOWNLOAD_DIR/inventory.tsv" | wc -l)"
block_bytes="$(awk -F'\t' 'NR>1{s+=$3} END{print s}' "$DOWNLOAD_DIR/inventory.tsv")"
[ "$planes" = "$EXPECTED_PLANES" ] || die "inventory has $planes planes, expected $EXPECTED_PLANES"
[ "$block_bytes" = "$EXPECTED_BLOCK_BYTES" ] || die "block bytes $block_bytes != $EXPECTED_BLOCK_BYTES"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
