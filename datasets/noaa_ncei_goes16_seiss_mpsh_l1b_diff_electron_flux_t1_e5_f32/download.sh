#!/usr/bin/env bash
# Fetch, for each of the 265 pinned GOES-16 SEISS MPS-HI L1b daily NetCDF4
# files (every 10th UTC day from 2018-01-01 to 2025-04-04), only the byte
# ranges needed to decode DiffElectronFluxes[:, telescope 0, band 4] from NOAA
# NCEI's public HTTPS archive.  Anonymous access only.
#   1. synthetic self-test of the range planner and decoders
#   2. one-byte liveness probe (HDF5 signature byte)
#   3. re-fetch the monthly directory listings and confirm every pinned file
#      is still listed with its pinned timestamp (fails if regenerated)
#   4. range passes (curl HTTP Range requests, 8 in parallel):
#        a. a 256 KiB head and a 64 KiB tail per file (all HDF5 metadata used;
#           a 4 MiB / 1 MiB tier is requested only if a day needs it); their
#           Content-Range must name the pinned file size
#        b. the exact stored byte range of each of the 43 DiffElectronFluxes
#           chunks (and of any label/product_time chunk outside head/tail),
#           taken from the chunk B-tree parsed out of a.
#      Each piece goes to <piece>.part and is promoted only at its exact length;
#      incomplete pieces are discarded and re-requested on the next pass.
#      Pieces are small (<= 4 MiB), so whole-piece retries replace curl -C -.
#   5. full semantic decode of every day from its pieces (checksummed HDF5
#      metadata, G16 globals, datatype/shape/filters/attributes/dimension ids,
#      Telescope-1 / ElectronEnergyBand-5 labels, product_time inside the UTC
#      day, every chunk inflating to exactly 409,600 bytes).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
INVENTORY="$RECIPE_DIR/files.tsv"
PY="$RECIPE_DIR/scripts/mpsh_e5.py"
BASE_URL="https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l1b/seis-l1b-mpsh"
UA="openzl-public-datasets-goes16-mpsh/1.0"
MAX_PASSES=8

mkdir -p "$DOWNLOAD_DIR/days" "$DOWNLOAD_DIR/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 "$RECIPE_DIR/scripts/selftest_mpsh_e5.py"

# 1. Liveness: one-byte range GET of the first pinned file.
first="$(awk -F'\t' 'NR==2 {print $2}' "$INVENTORY")"
stamp="${first#*_d}"
probe="$(curl --fail --silent --show-error --location --max-time 60 --retry 3 \
  --user-agent "$UA" --range 0-0 "$BASE_URL/${stamp:0:4}/${stamp:4:2}/$first" | od -An -tx1 | tr -d ' \n')"
if [ "$probe" != "89" ]; then
  echo "FATAL: liveness probe did not return the HDF5 signature byte (got '$probe')" >&2
  exit 1
fi
echo "liveness ok ($first)"

# 2. Monthly listings (small HTML pages): every pinned file must still be listed unchanged.
for key in $(python3 "$PY" months); do
  curl --fail --silent --show-error --location --max-time 120 --retry 5 --retry-delay 5 \
    --user-agent "$UA" -o "$DOWNLOAD_DIR/listings/$key.html" "$BASE_URL/${key:0:4}/${key:4:2}/"
done
python3 "$PY" check-listings --listings "$DOWNLOAD_DIR/listings" --inventory "$INVENTORY"

# 3. Range passes: metadata head/tail first, then chunk ranges, then retries.
CONFIG="$DOWNLOAD_DIR/curl_ranges.cfg"
done_ok=0
for pass in $(seq 1 "$MAX_PASSES"); do
  python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG" --user-agent "$UA"
  pending="$(grep -c '^url = ' "$CONFIG" || true)"
  if [ "$pending" = "0" ]; then
    echo "all ranges complete after pass=$pass"
    done_ok=1
    break
  fi
  echo "[$(date -Is)] pass=$pass fetching=$pending pieces"
  curl --parallel --parallel-max 8 --config "$CONFIG" || echo "curl reported failures on pass=$pass; revalidating"
done
if [ "$done_ok" != "1" ]; then
  python3 "$PY" plan --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR" --config "$CONFIG" --user-agent "$UA"
  if [ "$(grep -c '^url = ' "$CONFIG" || true)" != "0" ]; then
    echo "FATAL: ranges still incomplete after $MAX_PASSES passes" >&2
    exit 1
  fi
fi
rm -f "$CONFIG"

# 4. Semantic check: every day must decode to a valid DiffElectronFluxes[:,0,4] series.
python3 "$PY" check-downloads --inventory "$INVENTORY" --downloads "$DOWNLOAD_DIR"
echo "total_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
