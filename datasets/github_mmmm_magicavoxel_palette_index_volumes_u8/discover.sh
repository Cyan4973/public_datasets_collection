#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the download/build path.
# Uses a blob-less partial clone (tree listing + git blob ids only, no file
# contents) and 128-byte range GETs of each raw .vox file at the pinned commit,
# because the GitHub REST API is rate-limited from the collection network.
# Writes to a scratch directory; compare its sources.tsv with the committed one.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMIT="149a03053a1992cdfbd1a1cc041598f4aea53e75"
REPO_URL="https://github.com/mikelovesrobots/mmmm"
RAW_BASE="https://raw.githubusercontent.com/mikelovesrobots/mmmm/$COMMIT"
WORK="${DISCOVER_WORK:-/tmp/autocollect/github_mmmm_magicavoxel_palette_index_volumes_u8/discover}"

rm -rf "$WORK"
mkdir -p "$WORK/heads"
git clone -q --filter=blob:none --no-checkout "$REPO_URL" "$WORK/repo"
git -C "$WORK/repo" ls-tree "$COMMIT" vox/ > "$WORK/vox_tree.txt"

cut -f2 "$WORK/vox_tree.txt" | while read -r path; do
  name="${path#vox/}"
  curl --fail --silent --show-error --location --max-time 60 --retry 3 \
    --range 0-127 --dump-header "$WORK/heads/$name.hdr" \
    --output "$WORK/heads/$name.bin" "$RAW_BASE/$path"
done

python3 "$RECIPE_DIR/scripts/discover_sources.py" \
  --tree "$WORK/vox_tree.txt" --heads "$WORK/heads" --output "$WORK/sources.tsv"
if diff -q "$WORK/sources.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "sources.tsv reproduced exactly"
else
  echo "sources.tsv differs from the committed pin" >&2
  exit 1
fi
