#!/usr/bin/env bash
# Fetch the 36 pinned CMMD single-byte MG series (100 DICOM mammograms) from the
# public anonymous TCIA NBIA v1 API, with server-side per-file MD5 manifests.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
cd "$REPO_ROOT"
DATA_DIR="${DATA_DIR:-.data}"
ID="tcia_cmmd_native8bit_mammogram_pixels_u8"
BASE_URL="https://services.cancerimagingarchive.net/nbia-api/services/v1"
DL="$DATA_DIR/downloads/$ID"
LOG_DIR="$DATA_DIR/logs/$ID"
PINS="$RECIPE_DIR/pinned_series.tsv"
PY="python3 -I $RECIPE_DIR/scripts/cmmd_u8.py"

mkdir -p "$DL/metadata" "$DL/series" "$DL/inventory" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start $ID DATA_DIR=$DATA_DIR"

# 1. Catalog metadata (~1.2 MB JSON): re-derive the selection and license.
META="$DL/metadata/getSeries_CMMD.json"
curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 600 \
  --max-filesize 20000000 -o "$META.part" "$BASE_URL/getSeries?Collection=CMMD"
mv "$META.part" "$META"
$PY check-pins --metadata "$META" --pins "$PINS"

# 2. Series archives. getImageWithMD5Hash returns a deflate ZIP generated on the
#    fly (member timestamps change per request, so the ZIP bytes are not stable),
#    holding 0000000k.dcm plus md5hashes.csv. The server ignores Range, so a
#    partial file cannot be resumed: each archive (1-4 MB) is refetched whole.
#    Completed and validated archives are kept and re-checked on reruns.
n_pins=$(grep -cvE '^(#|ordinal)' "$PINS")
while IFS=$'\t' read -r ordinal uid count size; do
  name="$(printf '%02d' "$ordinal")_${uid}"
  zip="$DL/series/$name.zip"
  if [[ -s "$zip" ]] && $PY check-zip --download-dir "$DL" --pins "$PINS" --ordinal "$ordinal" >/dev/null 2>&1; then
    echo "cached ordinal=$ordinal/$n_pins images=$count"
    continue
  fi
  ok=0
  for attempt in 1 2 3; do
    rm -f "$zip.part"
    if curl -fsS -L --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 60000000 \
        -o "$zip.part" "$BASE_URL/getImageWithMD5Hash?SeriesInstanceUID=$uid"; then
      mv "$zip.part" "$zip"
      if $PY check-zip --download-dir "$DL" --pins "$PINS" --ordinal "$ordinal"; then
        ok=1
        break
      fi
      echo "validation failed for ordinal=$ordinal attempt=$attempt" >&2
      rm -f "$zip"
    else
      echo "curl failed for ordinal=$ordinal attempt=$attempt" >&2
    fi
    sleep 5
  done
  if [[ "$ok" != 1 ]]; then
    echo "ERROR: series ordinal=$ordinal uid=$uid could not be fetched and validated" >&2
    exit 1
  fi
  echo "fetched ordinal=$ordinal/$n_pins images=$count zip_bytes=$(stat -c %s "$zip")"
done < <(grep -vE '^(#|ordinal)' "$PINS")

n_zip=$(find "$DL/series" -name '*.zip' | wc -l)
n_inv=$(find "$DL/inventory" -name '*.json' | wc -l)
if [[ "$n_zip" != "$n_pins" || "$n_inv" != "$n_pins" ]]; then
  echo "ERROR: expected $n_pins archives and inventories, found $n_zip / $n_inv" >&2
  exit 1
fi
echo "download_bytes=$(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done $ID series=$n_pins"
