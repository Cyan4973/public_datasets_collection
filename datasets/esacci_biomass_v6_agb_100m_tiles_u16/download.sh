#!/usr/bin/env bash
# Download three pinned ESA CCI Biomass v6.0 AGB (MERGED, epoch 2020, 100 m)
# 10x10-degree GeoTIFF tiles from the anonymous CEDA archive, plus the
# dataset's 00README licence pointer and the ESA CCI Biomass terms PDF.
# Tiles are fetched resumably (.part + curl -C -) and must match the size and
# CEDA-catalogue MD5 pinned in scripts/tiles.tsv, parse as the expected
# GeoTIFF layout and decode sample strips; licence artefacts must match their
# pinned SHA-256 (a change is fatal so the licence gets re-reviewed).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="esacci_biomass_v6_agb_100m_tiles_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/geotiff/2020"
README_URL="https://dap.ceda.ac.uk/neodc/esacci/biomass/data/agb/maps/v6.0/00README_catalogue_and_licence.txt"
TERMS_URL="https://artefacts.ceda.ac.uk/licences/specific_licences/esacci_biomass_terms_and_conditions_v2.pdf"
UA="openzl-public-datasets-esacci-biomass/1.0"
PY="$RECIPE_DIR/scripts/agb.py"
TILES="$RECIPE_DIR/scripts/tiles.tsv"

mkdir -p "$DOWNLOAD_DIR/tif" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # small_get URL OUTPUT MAXBYTES
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 --max-time 300 \
    --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Licence artefacts (small; refetched every run, checked in step 3).
small_get "$README_URL" "$DOWNLOAD_DIR/00README_catalogue_and_licence.txt" 100000
small_get "$TERMS_URL" "$DOWNLOAD_DIR/esacci_biomass_terms_and_conditions_v2.pdf" 2000000

# 2. The three pinned tiles: resumable, size + MD5 checked before rename.
tail -n +2 "$TILES" | while IFS=$'\t' read -r tile name size md5 ul_lon ul_lat continent; do
  [ -n "$tile" ] || continue
  out="$DOWNLOAD_DIR/tif/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$size" ] && [ "$(md5sum "$out" | cut -d' ' -f1)" = "$md5" ]; then
    echo "cache_hit tile=$tile bytes=$size"
    continue
  fi
  rm -f "$out"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
      echo "oversized partial for $tile; restarting"
      rm -f "$out.part"
    fi
    echo "[$(date -Is)] fetch tile=$tile continent=$continent attempt=$attempt expected_bytes=$size"
    curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --continue-at - \
      --user-agent "$UA" --output "$out.part" "$BASE_URL/$name" < /dev/null || echo "curl exited non-zero for $tile (attempt $attempt)"
    have="$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
    if [ "$have" = "$size" ]; then
      got_md5="$(md5sum "$out.part" | cut -d' ' -f1)"
      if [ "$got_md5" = "$md5" ]; then
        mv "$out.part" "$out"
        echo "tile=$tile ok bytes=$size md5=$md5"
        ok=1
        break
      fi
      echo "md5 mismatch for $tile ($got_md5 != $md5); discarding partial"
      rm -f "$out.part"
    else
      echo "tile=$tile incomplete: have=$have want=$size"
    fi
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch $name" >&2
    exit 1
  fi
done

# 3. Semantic check: licence artefacts unchanged; each tile is a single-IFD
#    11250x11250 uint16 LZW GeoTIFF with 1-row strips at the expected
#    upper-left corner and 1/1125-degree pixels, and its first, middle and
#    last strips decode to exactly 22,500 bytes.
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
