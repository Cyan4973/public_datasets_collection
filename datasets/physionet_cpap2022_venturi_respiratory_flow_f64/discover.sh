#!/usr/bin/env bash
# Documents how scripts/cpap_pins.py was resolved (2026-12-25): fetch the
# release SHA256SUMS.txt, README.txt, LICENSE.txt and the nine
# processed-data/<folder>/ directory listings (small metadata requests only)
# into a scratch directory and regenerate the pins module from them.
# Usage: bash discover.sh [scratch_dir]   (writes scripts/cpap_pins.py)
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRATCH="${1:-/tmp/autocollect/physionet_cpap2022_venturi_respiratory_flow_f64/discover}"
BASE_URL="https://physionet.org/files/pressure-flow-circum-cpap/1.0.0"
mkdir -p "$SCRATCH/listings"
for f in SHA256SUMS.txt README.txt LICENSE.txt; do
  curl -fsSL --retry 5 --connect-timeout 30 --max-time 120 -o "$SCRATCH/$f" "$BASE_URL/$f"
done
for p in 0 4 8; do
  for t in norm pant deep; do
    curl -fsSL --retry 5 --connect-timeout 30 --max-time 120 \
      -o "$SCRATCH/listings/${p}cmH2O_${t}.html" "$BASE_URL/processed-data/${p}cmH2O_${t}/"
  done
done
python3 -I "$RECIPE_DIR/scripts/cpap_discover_pins.py" --sums "$SCRATCH/SHA256SUMS.txt" \
  --readme "$SCRATCH/README.txt" --license "$SCRATCH/LICENSE.txt" \
  --listings "$SCRATCH/listings" --out "$RECIPE_DIR/scripts/cpap_pins.py"
