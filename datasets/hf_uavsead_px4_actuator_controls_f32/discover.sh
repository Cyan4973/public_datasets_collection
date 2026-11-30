#!/usr/bin/env bash
# Documents how sources.tsv was resolved: pages the Hugging Face tree API at the
# pinned dataset revision (Link rel="next" cursor pagination), then applies the
# deterministic selection rule in scripts/uavsead_ulog.py select. Metadata only;
# downloads no .ulg payloads. Output goes to $DATA_DIR/discovery/<id>/ and is
# compared against the committed sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DATASET_ID="hf_uavsead_px4_actuator_controls_f32"
REVISION="b82785102cd780dc3b36e7d9053c2560fa606b09"
DISC_DIR="$DATA_DIR/discovery/$DATASET_ID"
PAGES="$DISC_DIR/tree_pages"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$PAGES" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/discover.$RUN_TS.log" "$LOG_DIR/discover.latest.log") 2>&1
echo "[$(date -Is)] discover start dataset=$DATASET_ID revision=$REVISION"

rm -f "$PAGES"/page_*.json "$PAGES"/hdr_*
url="https://huggingface.co/api/datasets/jzx5496/uav-flight-anomaly-dataset/tree/$REVISION/ulg_files?recursive=true&expand=false"
i=0
while [[ -n "$url" ]]; do
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
    -D "$PAGES/hdr_$i" -o "$PAGES/page_$i.json" "$url"
  url="$( { grep -i '^link:' "$PAGES/hdr_$i" || true; } | sed -n 's/.*<\([^>]*\)>; *rel="next".*/\1/p' | tr -d '\r' | tail -n 1)"
  i=$((i + 1))
  [[ $i -lt 50 ]] || { echo "too many pages" >&2; exit 1; }
done
echo "tree pages: $i"

python3 -I "$RECIPE_DIR/scripts/uavsead_ulog.py" select --pages-dir "$PAGES" \
  --out "$DISC_DIR/sources.generated.tsv" --stats "$DISC_DIR/selection_stats.json"
if cmp -s "$DISC_DIR/sources.generated.tsv" "$RECIPE_DIR/sources.tsv"; then
  echo "generated selection matches committed sources.tsv"
else
  echo "generated selection DIFFERS from committed sources.tsv ($DISC_DIR/sources.generated.tsv)"
fi
echo "[$(date -Is)] discover done"
