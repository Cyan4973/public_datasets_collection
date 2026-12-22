#!/usr/bin/env bash
# Metadata-only resolution of selection.tsv (already run on 2026-12-22; rerun
# only to re-derive the pinned selection). Fetches ~570 tar headers (512 B
# each) and 8 KiB gzip prefixes of the 316 Guys members; no voxel payloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
ID="ixi_guys_philips15t_tof_mra_i16"
OUT="$DATA_DIR/discovery/$ID"
LOG_DIR="$DATA_DIR/logs/$ID"
TAR_URL="https://biomedic.doc.ic.ac.uk/brain-development/downloads/IXI/IXI-MRA.tar"

mkdir -p "$OUT" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1
python3 -I "$RECIPE_DIR/scripts/discover_tar.py" "$TAR_URL" "$OUT/members.tsv" 12377712640
python3 -I "$RECIPE_DIR/scripts/probe_headers.py" "$TAR_URL" "$OUT/members.tsv" "$OUT/guys_headers.tsv"
python3 -I "$RECIPE_DIR/scripts/select_members.py" "$OUT/members.tsv" "$OUT/guys_headers.tsv" 18 "$OUT/selection.tsv"
echo "compare $OUT/selection.tsv with $RECIPE_DIR/selection.tsv (sha256 column is pinned after first acquisition)"
