#!/usr/bin/env bash
# Documents how scores_pinned.tsv was resolved. Not part of the download/build
# path: the committed scores_pinned.tsv is authoritative. Writes only to a
# scratch directory (default /tmp/autocollect/<id>/discover).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="openscore_string_quartets_mscx_note_pitch_u8"
COMMIT="2614b0b2958dd1ce3f52e172a43e5f4d0e29570f"
SCRATCH="${DISCOVER_DIR:-/tmp/autocollect/$DATASET_ID/discover}"
mkdir -p "$SCRATCH"

curl -fsSL --retry 3 --max-time 120 \
  -o "$SCRATCH/tree.json" \
  "https://api.github.com/repos/OpenScore/StringQuartets/git/trees/$COMMIT?recursive=1"
curl -fsSL --retry 3 --max-time 120 \
  -o "$SCRATCH/scores.tsv" \
  "https://raw.githubusercontent.com/OpenScore/StringQuartets/$COMMIT/data/scores.tsv"

python3 -I "$RECIPE_DIR/scripts/discover.py" \
  "$SCRATCH/tree.json" "$SCRATCH/scores.tsv" \
  "$RECIPE_DIR/rights_exclusions.tsv" "$SCRATCH/scores_pinned.tsv"

if cmp -s "$SCRATCH/scores_pinned.tsv" "$RECIPE_DIR/scores_pinned.tsv"; then
  echo "scores_pinned.tsv is up to date"
else
  echo "scores_pinned.tsv differs; regenerated copy at $SCRATCH/scores_pinned.tsv"
fi
