#!/usr/bin/env bash
# Download the 28 pinned EDGAR 2025 GHG CH4 TOTALS yearly gridmap zips
# (even years 1970..2024) listed in sources.tsv from the JRC open-data FTP
# mirror (anonymous HTTPS), plus the small copyright notice and readme.
#
# Each zip is fetched resumably into a .part file (curl -C -, stall-based
# abort, no hard --max-time), then accepted only if
#   * its size equals the pinned Content-Length,
#   * its SHA-256 equals the pin (when pinned),
#   * it holds exactly _readme.html + EDGAR_2025_GHG_CH4_<YYYY>_TOTALS_emi.nc
#     with valid CRCs, and
#   * the netCDF4/HDF5 member decodes: emissions is float32 LE (1800, 3600),
#     contiguous, unfiltered, release/substance/sector/year attributes match,
#     no NaN/inf, at most a bounded number of negative cells, and its sum matches the global_total attribute
#   (scripts/edgar.py check-zip).  Invalid files are discarded and re-fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="jrc_edgar2025_ch4_totals_grid_emissions_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/EDGAR_2025_GHG/CH4/TOTALS/emi_nc"
COPYRIGHT_URL="https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/EDGAR/datasets/copyright.txt"
README_URL="https://edgar.jrc.ec.europa.eu/readme/edgar_2025_ghg_readme.txt"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/edgar.py"
MAX_TRIES=4
UA="openzl-public-datasets-edgar/1.0"

mkdir -p "$DOWNLOAD_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$PY" selftest

# Licence and readme text (small, re-fetched each run, checked for the key lines).
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$DOWNLOAD_DIR/docs/copyright.txt.part" "$COPYRIGHT_URL"
grep -q "Creative Commons Attribution 4.0 International (CC BY 4.0)" "$DOWNLOAD_DIR/docs/copyright.txt.part" \
  || { echo "FATAL: copyright.txt no longer states CC BY 4.0" >&2; exit 1; }
mv "$DOWNLOAD_DIR/docs/copyright.txt.part" "$DOWNLOAD_DIR/docs/copyright.txt"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$DOWNLOAD_DIR/docs/edgar_2025_ghg_readme.txt.part" "$README_URL"
grep -q "ton substance / 0.1degree x 0.1degree / year for the .NetCDF files" "$DOWNLOAD_DIR/docs/edgar_2025_ghg_readme.txt.part" \
  || { echo "FATAL: readme units line changed" >&2; exit 1; }
mv "$DOWNLOAD_DIR/docs/edgar_2025_ghg_readme.txt.part" "$DOWNLOAD_DIR/docs/edgar_2025_ghg_readme.txt"

# Liveness: one-byte range GET on the first zip.
first="$(awk -F'\t' 'NR==2{print $2}' "$SOURCES")"
curl -fsSL --max-time 60 -A "$UA" -r 0-0 -o /dev/null "$BASE/$first" \
  || { echo "FATAL: $BASE/$first is not reachable" >&2; exit 1; }

tail -n +2 "$SOURCES" | while IFS=$'\t' read -r year zip_name _member size _sha _lm; do
  out="$DOWNLOAD_DIR/$zip_name"
  if [ -f "$out" ]; then
    if python3 -I "$PY" check-zip --sources "$SOURCES" --year "$year" --file "$out"; then
      echo "present $year"
      continue
    fi
    echo "discarding invalid local copy of $year"
    rm -f "$out"
  fi
  ok=0
  for try in $(seq 1 "$MAX_TRIES"); do
    echo "[$(date -Is)] fetch $year try=$try size=$size"
    # A .part already at (or past) full size cannot be resumed: start over.
    have="$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
    if [ "$have" -ge "$size" ]; then rm -f "$out.part"; fi
    if curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -A "$UA" \
        -o "$out.part" "$BASE/$zip_name"; then
      if python3 -I "$PY" check-zip --sources "$SOURCES" --year "$year" --file "$out.part"; then
        mv "$out.part" "$out"
        ok=1
        break
      fi
      # Transfer completed but the payload is invalid: restart from scratch.
      rm -f "$out.part"
    fi
    echo "attempt $try for $year failed; retrying"
    sleep 10
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not obtain a valid copy of $year after $MAX_TRIES tries" >&2
    exit 1
  fi
done

count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name 'EDGAR_2025_GHG_CH4_*_TOTALS_emi_nc.zip' | wc -l)"
if [ "$count" != "28" ]; then
  echo "FATAL: expected 28 zips, found $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
