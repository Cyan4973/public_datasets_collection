#!/usr/bin/env bash
# Authoring-time discovery (metadata only): regenerate sources.tsv,
# trajectories.tsv and meta_ranges.tsv, the pinned inputs of download.sh.
#
# 1. List data/ of compsciencelab/mdCATH at the pinned revision (HF tree API,
#    6 pages of up to 1000 entries, followed via the Link: rel="next" header).
# 2. Population = the 2,700 smallest domain files (size <= 564,420,972 B, the
#    median file size).  Sort their domain IDs and pick 80 evenly spaced,
#    centred ones: index floor((2i+1) * 2700 / 160), i = 0..79.
# 3. For each pick, walk the HDF5 metadata over HTTP byte ranges (16 KiB
#    aligned curl range GETs issued by scripts/mdcath_dssp.py discover):
#    superblock -> root group -> /<domain> (dense links) -> 5 temperature
#    groups -> 5 replica groups each -> dssp dataset header (dataspace,
#    datatype, layout), checking every lookup3 checksum.  The bytes the walk
#    read are merged (gaps <= 4 KiB, minus the dssp reference extents) into
#    meta_ranges.tsv with SHA-256 each; the 25 dssp extents per domain go to
#    trajectories.tsv.
#
# download.sh does NOT run this.  Listing JSON goes to DISCOVERY_DIR (default
# under /tmp).  Measured cost: ~22 range requests (~0.4 MB) and ~16 s per
# domain.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8"
DISCOVERY_DIR="${DISCOVERY_DIR:-${TMPDIR:-/tmp}/${DATASET_ID}_discovery}"
REVISION="5e3ed8aec62b689e01751db16275fdcdbc39e47f"
HF_REPO="compsciencelab/mdCATH"
UA="openzl-public-datasets-mdcath-dssp/1.0"
PY="$RECIPE_DIR/scripts/mdcath_dssp.py"

mkdir -p "$DISCOVERY_DIR/tree"
echo "[$(date -Is)] discovery start dir=$DISCOVERY_DIR"

url="https://huggingface.co/api/datasets/$HF_REPO/tree/$REVISION/data?limit=1000"
page=0
rm -f "$DISCOVERY_DIR"/tree/page_*.json
while [ -n "$url" ]; do
  out="$DISCOVERY_DIR/tree/page_$(printf '%02d' "$page").json"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --user-agent "$UA" --dump-header "$out.headers" --output "$out" "$url"
  url="$(sed -n 's/^[Ll]ink: *<\([^>]*\)>; *rel="next".*/\1/p' "$out.headers" | tr -d '\r' | head -n 1)"
  rm -f "$out.headers"
  page=$((page + 1))
  if [ "$page" -gt 20 ]; then
    echo "FATAL: tree pagination did not terminate" >&2
    exit 1
  fi
done
echo "tree_pages=$page"

python3 -I "$PY" discover --tree-dir "$DISCOVERY_DIR/tree" \
  --sources-out "$RECIPE_DIR/sources.tsv" --trajectories-out "$RECIPE_DIR/trajectories.tsv" \
  --meta-out "$RECIPE_DIR/meta_ranges.tsv"
echo "[$(date -Is)] discovery done"
