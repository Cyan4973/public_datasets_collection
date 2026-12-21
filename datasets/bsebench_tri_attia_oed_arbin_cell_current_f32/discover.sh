#!/usr/bin/env bash
# Documentation helper (not part of the acceptance path): re-resolve the file
# selection from the pinned mirror revision. Fetches the HF tree listing and
# SHA256SUMS.txt into a scratch directory and regenerates selection.tsv and
# excluded.tsv in a scratch directory for diffing against the committed copies.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REVISION="d708eaba2379fdb87839e05e080073de012f5815"
HF_REPO="bsebench-org/tri-attia-fast-charge-2020-raw"
OUT="${1:-/tmp/discover_bsebench_tri_attia}"
mkdir -p "$OUT"
curl -fsSL --retry 5 --max-time 300 -o "$OUT/tree.json" \
  "https://huggingface.co/api/datasets/$HF_REPO/tree/$REVISION?recursive=true"
curl -fsSL --retry 5 --max-time 300 -o "$OUT/SHA256SUMS.txt" \
  "https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/SHA256SUMS.txt"
python3 -I "$RECIPE_DIR/scripts/discover.py" "$OUT/tree.json" "$OUT/SHA256SUMS.txt" \
  "$OUT/selection.tsv" "$OUT/excluded.tsv"
diff "$OUT/selection.tsv" "$RECIPE_DIR/selection.tsv" && diff "$OUT/excluded.tsv" "$RECIPE_DIR/excluded.tsv" \
  && echo "selection unchanged"
