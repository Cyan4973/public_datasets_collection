#!/usr/bin/env bash
# Documents how sources.tsv was resolved (metadata only; never fetches FLAGS data units):
#  1. anonymous S3 ListObjectsV2 of qr2/level2/ (week groups), of each 2025 group's runs and
#     detector directories, and of every detector-1 directory (paginated)
#  2. header-only range probes (PRIMARY+IMAGE headers <= 115,200 bytes, FLAGS header <= 57,600
#     bytes, If-Match on the listed ETag); scripts/discover.py checks the regime, writes sources.tsv
# Scratch goes to $DISCOVER_DIR (default /tmp/autocollect/<id>/discover), not into the recipe.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="irsa_spherex_qr2_l2_flags_bitfield_word_u32"
DISCOVER_DIR="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$DISCOVER_DIR"
python3 "$RECIPE_DIR/scripts/discover.py" "$DISCOVER_DIR" "$RECIPE_DIR/sources.tsv"
