#!/usr/bin/env bash
# Documentation / audit helper, not part of download/build/verify.
# Re-resolves the .stl file list of the pinned commit from git tree objects
# only (blobless, no checkout: no level content is fetched) and checks that
# files.tsv lists exactly those paths with the same git blob SHA-1 ids.
# Sizes and SHA-256 in files.tsv were computed from the fetched files and are
# re-checked by download.sh.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMIT="12c499b8bdc5bb6158f819d61e2db105f82a4b08"
WORK="${TMPDIR:-/tmp}/supertux_discover.$$"
trap 'rm -rf "$WORK"' EXIT
git clone --quiet --filter=blob:none --no-checkout --depth 1 \
  https://github.com/SuperTux/supertux.git "$WORK/repo"
git -C "$WORK/repo" fetch --quiet --filter=blob:none --depth 1 origin "$COMMIT"
# ls-tree without -l reads tree objects only (no lazy blob fetch).
git -C "$WORK/repo" ls-tree -r "$COMMIT" data/levels \
  | awk '$4 ~ /^data\/levels\/(world1|world2|bonus1|revenge_in_redmond|misc)\/[^\/]+\.stl$/ {sub("data/levels/","",$4); print $4 "\t" $3}' \
  | sort > "$WORK/tree.tsv"
awk -F'\t' '!/^#/ {print $1 "\t" $3}' "$RECIPE_DIR/files.tsv" | sort > "$WORK/pinned.tsv"
if diff -u "$WORK/pinned.tsv" "$WORK/tree.tsv"; then
  echo "files.tsv matches tree of $COMMIT ($(wc -l < "$WORK/tree.tsv") .stl files)"
else
  echo "files.tsv differs from tree of $COMMIT" >&2
  exit 1
fi
