#!/usr/bin/env bash
# Fetch the 7 pinned LOLA GDR polar LDEC count maps (PDS3 .lbl + raw .img).
# Primary: NASA PDS Geosciences Node. Fallback: LOLA team mirror at MIT
# (imbrium.mit.edu, upper-case file names, identical bytes). Every file is
# checked against the size and MD5 pinned in sources.tsv (taken from the PDS
# volume MD5 list lrolol_1xxx_261215.md5), then labels are parsed and the
# declarations required by the recipe are enforced.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="nasa_pds_lro_lola_gdr_polar_shot_count_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1

PRIMARY="https://pds-geosciences.wustl.edu/lro/lro-l-lola-3-rdr-v1/lrolol_1xxx/data/lola_gdr/polar/img"
MIRROR="https://imbrium.mit.edu/DATA/LOLA_GDR/POLAR/IMG"
CURL_BIG=(curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 -sS)
CURL_SMALL=(curl -fL --retry 5 --retry-delay 3 --max-time 120 -sS)

echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"
python3 -I "$RECIPE_DIR/scripts/ldec.py" selftest

file_size() { stat -c %s "$1"; }
file_md5() { md5sum "$1" | cut -d' ' -f1; }

# fetch_small <dest> <expected_bytes> <expected_md5> <url>...
fetch_small() {
  local dest="$1" bytes="$2" md5="$3"; shift 3
  if [[ -f "$dest" && "$(file_size "$dest")" == "$bytes" && "$(file_md5 "$dest")" == "$md5" ]]; then
    echo "cache_hit $dest"; return 0
  fi
  local url
  for url in "$@"; do
    rm -f "$dest.part"
    if "${CURL_SMALL[@]}" --max-filesize 100000 -o "$dest.part" "$url" \
       && [[ "$(file_size "$dest.part")" == "$bytes" && "$(file_md5 "$dest.part")" == "$md5" ]]; then
      mv "$dest.part" "$dest"; echo "fetched $dest <- $url"; return 0
    fi
    echo "warn: $url failed or mismatched (size/md5)" >&2
  done
  rm -f "$dest.part"; echo "error: could not fetch valid $dest" >&2; return 1
}

# fetch_big <dest> <expected_bytes> <expected_md5> <url>...
fetch_big() {
  local dest="$1" bytes="$2" md5="$3"; shift 3
  if [[ -f "$dest" && "$(file_size "$dest")" == "$bytes" ]]; then
    if [[ "$(file_md5 "$dest")" == "$md5" ]]; then echo "cache_hit $dest"; return 0; fi
    echo "warn: cached $dest has wrong md5, refetching" >&2; rm -f "$dest"
  fi
  local url have round
  for round in 1 2 3; do
  for url in "$@"; do
    if [[ -f "$dest.part" ]]; then
      have="$(file_size "$dest.part")"
      if (( have > bytes )); then rm -f "$dest.part"; fi
    fi
    echo "[$(date -Is)] round=$round get $url -> $dest.part (expect $bytes bytes)"
    if "${CURL_BIG[@]}" -o "$dest.part" "$url" \
       || [[ -f "$dest.part" && "$(file_size "$dest.part")" == "$bytes" ]]; then
      if [[ "$(file_size "$dest.part")" == "$bytes" ]]; then
        if [[ "$(file_md5 "$dest.part")" == "$md5" ]]; then
          mv "$dest.part" "$dest"; echo "fetched $dest md5=$md5"; return 0
        fi
        echo "warn: $dest.part md5 mismatch, discarding" >&2; rm -f "$dest.part"
      else
        echo "warn: $dest.part size $(file_size "$dest.part") != $bytes" >&2
      fi
    else
      echo "warn: curl failed for $url (partial kept for resume)" >&2
    fi
  done
  echo "round $round failed for $dest; sleeping 30 s" >&2; sleep 30
  done
  echo "error: could not fetch valid $dest" >&2; return 1
}

total=0
while IFS=$'\t' read -r product pole scale lines minlat img_bytes img_md5 lbl_bytes lbl_md5 _rest; do
  [[ "$product" == "product" ]] && continue
  up="${product^^}"
  fetch_small "$DOWNLOAD_DIR/$product.lbl" "$lbl_bytes" "$lbl_md5" \
    "$PRIMARY/$product.lbl" "$MIRROR/$up.LBL"
  fetch_big "$DOWNLOAD_DIR/$product.img" "$img_bytes" "$img_md5" \
    "$PRIMARY/$product.img" "$MIRROR/$up.IMG"
  total=$((total + img_bytes))
done < "$RECIPE_DIR/sources.tsv"
echo "img_bytes_total=$total"

DATA_DIR="$DATA_DIR" python3 -I "$RECIPE_DIR/scripts/ldec.py" validate-downloads --data-dir "$DATA_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
