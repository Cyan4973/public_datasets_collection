#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (not run by the driver and
# not needed for a rebuild). See scripts/discover.py for the selection rules:
# every 30th Mercury-orbit day (offset 15) of data/{orb,ob2,ob3,ob4,ob5}, VIS
# products with >= 50 rows, row headers probed with HTTP multi-range requests,
# labels fetched, MD5s looked up in index/md5.tab by range-request bisection.
# Transfer: listings, ~14 MB of multipart row headers, 407 labels, md5.tab rows.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_mascs_virs_vis_spectra_i16"
WORK="$DATA_DIR/discover/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
mkdir -p "$WORK" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

python3 -I "$RECIPE_DIR/scripts/discover.py" \
  --out "$WORK/sources.tsv" --report "$WORK/discovery_report.tsv"
echo "compare $WORK/sources.tsv with $RECIPE_DIR/sources.tsv"
