#!/usr/bin/env bash
# Fetch the 49 pinned LiCSAR *.geo.cc.tif coherence rasters listed in sources.tsv
# (one short-baseline interferogram per frame). For each row: confirm the file
# is still listed in its Apache pair directory, fetch it resumably
# (curl -C - into .part, stall-bounded), check the pinned size (and SHA-256
# once pinned), then fully decode and validate it before accepting it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="comet_licsar_s1_interferogram_coherence_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RASTER_DIR="$DOWNLOAD_DIR/rasters"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-licsar-download/1.0"
BASE="https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public"
EXPECTED_COUNT=49
EXPECTED_BYTES=202573443

mkdir -p "$RASTER_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$RECIPE_DIR/scripts/licsar_cc.py" selftest

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
printf 'track\tframe\tpair\tfilename\tsize_bytes\tlast_modified_now\tsha256\turl\n' > "$PLAN.tmp"

count=0
bytes=0
while IFS=$'\t' read -r track frame pair baseline filename size_bytes last_modified width height rps probe_zf sha256 url; do
  [[ "$track" != "track" ]] || continue
  [[ "$url" == "$BASE/$track/$frame/interferograms/$pair/$filename" ]] || {
    echo "unexpected url for $frame/$filename: $url" >&2; exit 1; }
  [[ "$filename" == "$pair.geo.cc.tif" ]] || { echo "not a geo.cc.tif: $filename" >&2; exit 1; }
  [[ "$baseline" == 6 || "$baseline" == 12 ]] || { echo "baseline $baseline not 6/12 d" >&2; exit 1; }
  mkdir -p "$RASTER_DIR/$frame"
  target="$RASTER_DIR/$frame/$filename"
  lm_now="-"
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit $frame/$filename bytes=$size_bytes"
  else
    rm -f "$target"
    # Apache listing check: the pair directory must still list this exact file.
    listing="$(curl --globoff --fail --silent --show-error --location --retry 5 --retry-delay 5 \
      --retry-all-errors --max-time 120 --user-agent "$UA" "$BASE/$track/$frame/interferograms/$pair/")"
    grep -q "href=\"$filename\"" <<<"$listing" || {
      echo "listing of $frame/$pair no longer shows $filename" >&2; exit 1; }
    lm_now="$(curl --globoff --fail --silent --show-error --location --head --retry 5 --retry-delay 5 \
      --retry-all-errors --max-time 120 --user-agent "$UA" "$url" \
      | tr -d '\r' | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
    [[ -n "$lm_now" ]] || lm_now="-"
    if [[ "$lm_now" != "$last_modified" ]]; then
      echo "note: $frame/$filename Last-Modified now '$lm_now', pinned '$last_modified' (size/sha256 decide)"
    fi
    part="$target.part"
    have=0
    [[ -f "$part" ]] && have="$(stat -c %s "$part")"
    if (( have > size_bytes )); then
      echo "oversized partial $part ($have > $size_bytes); restarting"
      rm -f "$part"
      have=0
    fi
    if (( have < size_bytes )); then
      echo "fetch $frame/$pair bytes=$size_bytes resume_from=$have"
      curl --globoff --fail --silent --show-error --location \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    actual="$(stat -c %s "$part")"
    [[ "$actual" == "$size_bytes" ]] || {
      echo "size mismatch $frame/$filename expected=$size_bytes actual=$actual" >&2
      exit 1
    }
    mv "$part" "$target"
  fi
  actual_sha="$(sha256sum "$target" | awk '{print $1}')"
  # sources.tsv uses "-" for a not-yet-pinned hash (no column may be empty)
  if [[ "$sha256" != "-" && "$sha256" != "$actual_sha" ]]; then
    echo "sha256 mismatch $frame/$filename expected=$sha256 actual=$actual_sha" >&2
    exit 1
  fi
  # semantic validation: classic/Big TIFF, uint8 single band, Deflate +
  # Predictor 2, 0.001 deg grid, pinned raster size, every strip decodes,
  # >= 100 distinct codes, no single value covering > 70 % of the raster
  python3 -I "$RECIPE_DIR/scripts/licsar_cc.py" check "$target" --width "$width" --height "$height"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$track" "$frame" "$pair" "$filename" "$size_bytes" \
    "$lm_now" "$actual_sha" "$url" >> "$PLAN.tmp"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_COUNT" ]] || { echo "unexpected raster count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected total bytes $bytes" >&2; exit 1; }
mv "$PLAN.tmp" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
