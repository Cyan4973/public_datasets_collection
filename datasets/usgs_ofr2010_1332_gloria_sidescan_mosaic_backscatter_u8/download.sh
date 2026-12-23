#!/usr/bin/env bash
# Fetch the 30 pinned GLORIA 50 m quadrangle zips listed in sheets.tsv from
# pubs.usgs.gov (USGS OFR 2010-1332), resumably, and reject any payload whose
# size or Last-Modified differs from the pin or whose TIFF/metadata is not the
# expected 8-bit single-band uncompressed GLORIA mosaic.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="usgs_ofr2010_1332_gloria_sidescan_mosaic_backscatter_u8"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
DL_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-usgs-gloria-download/1.0"
EXPECTED_FILES=30
EXPECTED_BYTES=347032071

mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_dir=$DATA_DIR"

plan="$DL_DIR/download_manifest.tsv"
printf 'region\tsheet\tsize_bytes\tlast_modified\tsha256\turl\n' > "$plan.tmp"
files=0
bytes=0
while IFS=$'\t' read -r region sheet size_bytes last_modified etag url; do
  [[ "$region" != "region" ]] || continue
  [[ "$region" =~ ^[a-z0-9_]+$ && "$sheet" =~ ^[a-z0-9]+_q[0-9][0-9]$ ]] || { echo "bad sheets.tsv row: $region $sheet" >&2; exit 1; }
  [[ "$url" == "https://pubs.usgs.gov/of/2010/1332/gloria_data/$region/$sheet.zip" ]] || { echo "unexpected url $url" >&2; exit 1; }
  mkdir -p "$DL_DIR/$region"
  target="$DL_DIR/$region/$sheet.zip"
  part="$target.part"
  hdr="$target.headers"
  if [[ -f "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit $region/$sheet bytes=$size_bytes"
  else
    rm -f "$target"
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size_bytes" ]]; then
      echo "fetch $region/$sheet bytes=$size_bytes"
      curl --globoff --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize 60000000 --user-agent "$UA" \
        --dump-header "$hdr" --output "$part" "$url"
      served_lm="$(tr -d '\r' < "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
      if [[ -n "$served_lm" && "$served_lm" != "$last_modified" ]]; then
        echo "last-modified mismatch $region/$sheet pinned='$last_modified' served='$served_lm'" >&2
        rm -f "$part"
        exit 1
      fi
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch $region/$sheet expected=$size_bytes actual=$actual" >&2
      rm -f "$part"
      exit 1
    fi
    if ! python3 -I -B "$RECIPE_DIR/scripts/build_gloria.py" validate "$part" "$sheet"; then
      echo "semantic validation failed $region/$sheet; removing payload" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
    rm -f "$hdr"
  fi
  sha="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$region" "$sheet" "$size_bytes" "$last_modified" "$sha" "$url" >> "$plan.tmp"
  files=$((files + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sheets.tsv"

[[ "$files" = "$EXPECTED_FILES" ]] || { echo "unexpected file count $files" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }
mv "$plan.tmp" "$plan"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$files bytes=$bytes"
