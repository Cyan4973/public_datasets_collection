#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Not part of the acceptance path.
#
# 1. Lists the top level of the public boreas bucket and keeps the
#    boreas-2024-12-DD-HH-MM drive sequences (the December 2024 Aeva campaign).
#    boreas-2024-12-05-13-36-aeva-lidar-calib does not match the pattern and is
#    excluded, as are the 2022-08 sequences (aeva_without_intensity/, a
#    different record layout) and the 2025 sequences (later campaigns).
# 2. Requires an aeva/ folder in every kept sequence, then lists it with
#    ListObjectsV2 (list-type=2) following continuation tokens, recording key,
#    size and ETag (plain MD5: every frame is a single-part upload).
# 3. Selects 6 frames per sequence, centred in equal timestamp-order strata
#    (index floor((2k+1) n / 12), k = 0..5), writes sources.tsv and diffs it
#    against the pinned copy.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="boreas_aeva_fmcw_lidar_reflectivity_f32"
OUT_DIR="${DISCOVER_OUT:-$DATA_ROOT/discovery/$DATASET_ID}"
TOOL="$RECIPE_DIR/scripts/boreas_aeva.py"
BUCKET="https://boreas.s3.amazonaws.com"
CURL=(curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120)
mkdir -p "$OUT_DIR/listings" "$OUT_DIR/pages"
exec > >(tee "$OUT_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start"

"${CURL[@]}" "$BUCKET/?list-type=2&delimiter=/" -o "$OUT_DIR/root.xml"
grep -q '<IsTruncated>false</IsTruncated>' "$OUT_DIR/root.xml" || { echo "FATAL: root listing truncated" >&2; exit 1; }
mapfile -t seqs < <(grep -o '<Prefix>boreas-2024-12-[0-9][0-9]-[0-9][0-9]-[0-9][0-9]/</Prefix>' "$OUT_DIR/root.xml" \
  | sed -e 's#<Prefix>##' -e 's#/</Prefix>##' | sort)
echo "december_2024_drive_sequences=${#seqs[@]}"
[ "${#seqs[@]}" -ge 20 ] || { echo "FATAL: too few sequences" >&2; exit 1; }

rm -f "$OUT_DIR"/listings/*.tsv
for seq in "${seqs[@]}"; do
  "${CURL[@]}" "$BUCKET/?list-type=2&delimiter=/&prefix=$seq/" -o "$OUT_DIR/pages/sub.xml"
  if ! grep -q "<Prefix>$seq/aeva/</Prefix>" "$OUT_DIR/pages/sub.xml"; then
    echo "FATAL: $seq has no aeva/ folder" >&2
    exit 1
  fi
  cont=""
  page=0
  while :; do
    url="$BUCKET/?list-type=2&prefix=$seq/aeva/"
    [ -n "$cont" ] && url="$url&continuation-token=$cont"
    "${CURL[@]}" "$url" -o "$OUT_DIR/pages/page.xml"
    cont="$(python3 "$TOOL" parse-listing --xml "$OUT_DIR/pages/page.xml" --append "$OUT_DIR/listings/$seq.tsv")"
    page=$((page + 1))
    [ -z "$cont" ] && break
  done
  echo "$seq pages=$page frames=$(wc -l < "$OUT_DIR/listings/$seq.tsv")"
done

python3 "$TOOL" select --listing-dir "$OUT_DIR/listings" --per-sequence 6 --out "$OUT_DIR/sources.tsv"
if [ -f "$RECIPE_DIR/sources.tsv" ]; then
  diff -u "$RECIPE_DIR/sources.tsv" "$OUT_DIR/sources.tsv" && echo "selection matches pinned sources.tsv"
fi
echo "[$(date -Is)] discover done"
