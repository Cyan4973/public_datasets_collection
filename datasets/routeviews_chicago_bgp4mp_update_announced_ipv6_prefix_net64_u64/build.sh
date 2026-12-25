#!/usr/bin/env bash
# Build one uint64 announced-IPv6-prefix-network (upper 64 bits) sample per UPDATES file from local downloads only (resumable per sample, parallel; BUILD_JOBS).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="routeviews_chicago_bgp4mp_update_announced_ipv6_prefix_net64_u64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/build.$RUN_TS.log" "$LOG_DIR/build.latest.log") 2>&1
echo "[$(date -Is)] build start dataset=$DATASET_ID"
# synthetic-MRT parser self-test (AS2/AS4, BGP4MP/ET, ADD-PATH labelled and mislabelled, extended-length attributes,
# next hops 16/32, MP_REACH other AFI/SAFI, MP_UNREACH, classic NLRI, >/64 drops, malformed skips, truncated tail, rejects)
python3 -I "$RECIPE_DIR/scripts/rv6.py" selftest
python3 -I "$RECIPE_DIR/scripts/rv6.py" build \
  --manifest "$RECIPE_DIR/manifest.toml" \
  --data-root "$DATA_ROOT" \
  --jobs "${BUILD_JOBS:-0}"

echo "[$(date -Is)] build done dataset=$DATASET_ID"
