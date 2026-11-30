#!/usr/bin/env bash
# Authoring helper (not part of the download/build path): regenerate runs.tsv
# from the live Mendeley public API record and filelist.csv.
#   bash discover.sh > runs.tsv
# download.sh performs the same derivation and requires a byte-exact match with
# the committed runs.tsv, so a changed upstream deposit fails loudly.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="$(mktemp -d /tmp/mendeley_milling_discover.XXXXXX)"
trap 'rm -rf "$SCRATCH"' EXIT
curl -fsSL --max-time 600 -o "$SCRATCH/api.json" "https://data.mendeley.com/public-api/datasets/zpxs87bjt8"
curl -fsSL --max-time 600 -o "$SCRATCH/filelist.csv" \
  "https://data.mendeley.com/public-files/datasets/zpxs87bjt8/files/01d97477-db7e-480d-b448-1e6c3fc8fe08/file_downloaded"
echo "a9d974cdadf6a00a847dd8ac05bd6ef65a08f927e32fa7356b3ae982f896b5cb  $SCRATCH/filelist.csv" | sha256sum -c - >&2
PYTHONDONTWRITEBYTECODE=1 python3 "$RECIPE_DIR/scripts/select_runs.py" "$SCRATCH/api.json" "$SCRATCH/filelist.csv"
