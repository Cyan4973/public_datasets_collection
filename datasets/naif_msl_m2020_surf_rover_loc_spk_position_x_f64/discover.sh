#!/usr/bin/env bash
# Metadata-only discovery (not part of the download/build path): fetch the two
# NAIF SPK directory listings, then let scripts/discover.py probe each
# surf_rover_loc kernel with byte-range reads and write a fresh sources.tsv
# and segments.tsv (without SHA-256 pins) for comparison with the committed ones.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="${1:-/tmp/autocollect/naif_msl_m2020_surf_rover_loc_spk_position_x_f64/discover}"
mkdir -p "${OUT_DIR}"
curl -sS -f -L --max-time 120 -o "${OUT_DIR}/msl_spk.html" \
  "https://naif.jpl.nasa.gov/pub/naif/pds/data/msl-m-spice-6-v1.0/mslsp_1000/data/spk/"
curl -sS -f -L --max-time 120 -o "${OUT_DIR}/m2020_spk.html" \
  "https://naif.jpl.nasa.gov/pub/naif/pds/pds4/mars2020/mars2020_spice/spice_kernels/spk/"
PYTHONDONTWRITEBYTECODE=1 python3 -I "${SCRIPT_DIR}/scripts/discover.py" \
  --msl-listing "${OUT_DIR}/msl_spk.html" --m2020-listing "${OUT_DIR}/m2020_spk.html" \
  --out "${OUT_DIR}/sources.discovered.tsv" --segments-out "${OUT_DIR}/segments.discovered.tsv"
echo "wrote ${OUT_DIR}/sources.discovered.tsv and ${OUT_DIR}/segments.discovered.tsv"
