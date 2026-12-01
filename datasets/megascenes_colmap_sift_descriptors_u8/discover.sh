#!/usr/bin/env bash
# Documents how sources.tsv was resolved (run 2026-11-30). Not part of the
# download/build path: download.sh uses the pinned sources.tsv only.
# Anonymous S3 ListObjectsV2 of s3://megascenes/databases/descriptors/000/
# (scene IDs 000000-000999; one page, 989 keys, not truncated), then
# `megascenes_descriptors.py plan` applies the fixed selection rule:
#   pool  = descriptors.db.gz keys with 1 KiB < size <= 16 MiB, sorted by key
#           (drops the 17 empty 285-byte DBs and bounds the transfer)
#   pick  = pool[floor(i * len(pool) / 48)] for i in 0..47 (even spread over
#           the sorted pool; no per-object choice by size or content)
# All picked objects are single-part uploads, so ETag == MD5.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="megascenes_colmap_sift_descriptors_u8"
OUT_DIR="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
URL="https://megascenes.s3.us-west-2.amazonaws.com/?list-type=2&prefix=databases/descriptors/000/&max-keys=1000"

mkdir -p "$OUT_DIR"
curl --fail --silent --show-error --max-time 120 --retry 5 -o "$OUT_DIR/page1.xml" "$URL"
grep -q '<IsTruncated>false</IsTruncated>' "$OUT_DIR/page1.xml" || { echo "listing truncated" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/megascenes_descriptors.py" plan --out "$OUT_DIR/sources.tsv" "$OUT_DIR/page1.xml"
if diff -q "$OUT_DIR/sources.tsv" "$RECIPE_DIR/sources.tsv" >/dev/null; then
  echo "listing matches pinned sources.tsv"
else
  echo "listing differs from pinned sources.tsv (see $OUT_DIR/sources.tsv)"
fi
