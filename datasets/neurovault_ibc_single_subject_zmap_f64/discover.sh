#!/usr/bin/env bash
# Documentation of how selection.tsv was resolved (not needed for download).
# Fetches the full paged API listing of NeuroVault collection 6618 (96 pages,
# ~19 MB of JSON; the API is slow, ~5 s/page) into a scratch directory and
# re-runs the deterministic selection. Output must equal selection.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${DISCOVER_DIR:-/tmp/autocollect/neurovault_ibc_single_subject_zmap_f64/api}"
mkdir -p "$SCRATCH"
for off in $(seq 0 100 9500); do
  out="$SCRATCH/p$(printf %04d $((off / 100))).json"
  [[ -s "$out" ]] && continue
  curl -fsSL --retry 5 --retry-delay 5 --max-time 180 -o "$out.part" \
    "https://neurovault.org/api/collections/6618/images/?format=json&limit=100&offset=$off"
  mv "$out.part" "$out"
  sleep 0.3
done
python3 -I "$RECIPE_DIR/scripts/select_maps.py" "$SCRATCH/p*.json" "$SCRATCH/selection.tsv"
if cmp -s "$SCRATCH/selection.tsv" "$RECIPE_DIR/selection.tsv"; then
  echo "selection.tsv reproduced exactly"
else
  echo "selection differs from pinned selection.tsv (upstream listing changed?)" >&2
  diff "$RECIPE_DIR/selection.tsv" "$SCRATCH/selection.tsv" | head -20 >&2
  exit 1
fi
