#!/usr/bin/env bash
# Download the two pinned ExoMolOP TauREx R15000 cross-section HDF5 files
# (H2O POKAZATEL, CH4 YT34to10) as whole files, resumable, and validate each
# one structurally (HDF5 walk: xsecarr (22,27,76744) H5T_IEEE_F64LE,
# contiguous, unfiltered, pinned offset; identity strings; P/T grids) before
# accepting it. Pins live in sources.tsv.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="exomolop_taurex_r15000_molecular_xsec_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-exomolop-xsec/1.0"
ALLOW_DRIFT="${EXOMOLOP_ALLOW_METADATA_DRIFT:-0}"

mkdir -p "$DOWNLOAD_DIR/headers" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Licence page snapshot (small) for provenance; must still state CC BY-SA 4.0.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/headers/licence.html.part" \
  "https://www.exomol.com/data/licence/"
if ! grep -q "Creative Commons Attribution-ShareAlike 4.0 International" "$DOWNLOAD_DIR/headers/licence.html.part"; then
  echo "FATAL: ExoMol licence page no longer states CC BY-SA 4.0" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/headers/licence.html.part" "$DOWNLOAD_DIR/headers/licence.html"
echo "licence_check=ok CC-BY-SA-4.0"

tail -n +2 "$RECIPE_DIR/sources.tsv" | while IFS=$'\t' read -r molecule key url size last_modified etag sha256 xoff goff links; do
  name="${url##*/}"
  final="$DOWNLOAD_DIR/$name"
  part="$final.part"
  echo "--- $molecule $key"

  if [ -s "$final" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$RECIPE_DIR/scripts/exomolop_xsec.py" validate-source --file "$final" --molecule "$molecule" \
        > "$DOWNLOAD_DIR/headers/$name.validation.json"; then
      cat "$DOWNLOAD_DIR/headers/$name.validation.json"
      echo "cache_hit $name"
      continue
    fi
    echo "cached $name failed validation; re-downloading"
    rm -f "$final"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$final" "$part"

  # Metadata pin: Content-Length and Last-Modified must match sources.tsv.
  head_file="$DOWNLOAD_DIR/headers/$name.head"
  curl --fail --silent --show-error --location --head --retry 5 --retry-delay 3 --max-time 120 \
    --user-agent "$UA" --output /dev/null --dump-header "$head_file" "$url"
  remote_len="$(grep -i '^content-length:' "$head_file" | tail -n 1 | tr -d '\r' | awk '{print $2}')"
  remote_lm="$(grep -i '^last-modified:' "$head_file" | tail -n 1 | tr -d '\r' | cut -d' ' -f2-)"
  echo "remote content_length=$remote_len last_modified=$remote_lm"
  if [ "$remote_len" != "$size" ] || [ "$remote_lm" != "$last_modified" ]; then
    if [ "$ALLOW_DRIFT" != "1" ]; then
      echo "FATAL: $name metadata drift (pinned size=$size last_modified=$last_modified)" >&2
      exit 1
    fi
    echo "WARNING: metadata drift tolerated by EXOMOLOP_ALLOW_METADATA_DRIFT=1; structural pins still apply"
  fi

  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
    echo "oversized partial file; restarting $name"
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(stat -c %s "$part")" -lt "$size" ]; then
    curl --fail --show-error --location --silent \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$url"
  fi
  got="$(stat -c %s "$part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: $name size $got != pinned $size" >&2
    exit 1
  fi
  python3 -I "$RECIPE_DIR/scripts/exomolop_xsec.py" validate-source --file "$part" --molecule "$molecule" \
    > "$DOWNLOAD_DIR/headers/$name.validation.json"
  cat "$DOWNLOAD_DIR/headers/$name.validation.json"
  mv "$part" "$final"
  echo "downloaded $name bytes=$got"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
