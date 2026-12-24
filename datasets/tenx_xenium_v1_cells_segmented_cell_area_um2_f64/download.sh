#!/usr/bin/env bash
# Fetch the complete <run>_cells.csv.gz of each pinned Xenium Onboard 1.0.2 run
# (6.1-39.0 MB each, 187,596,585 bytes total) plus the Wayback snapshots of the
# 10x dataset pages that carry the CC BY 4.0 statement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tenx_xenium_v1_cells_segmented_cell_area_um2_f64"
BASE_URL="https://cf.10xgenomics.com/samples/xenium/1.0.2"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-xenium-cells/1.0"
HELPER="$RECIPE_DIR/scripts/xenium_cell_area.py"

mkdir -p "$DOWNLOAD_DIR/cells" "$DOWNLOAD_DIR/pages" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

# ---------------------------------------------------------------- license pages
while IFS=$'\t' read -r slug ts sha; do
  case "$slug" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/pages/$slug.html"
  if [ ! -s "$out" ]; then
    curl --fail --silent --show-error --location --retry 6 --retry-delay 10 \
      --retry-all-errors --max-time 180 --max-filesize 5000000 \
      --user-agent "$UA" --output "$out.part" \
      "http://web.archive.org/web/${ts}id_/https://www.10xgenomics.com/datasets/$slug"
    mv "$out.part" "$out"
  fi
  actual="$(sha256sum "$out" | cut -d' ' -f1)"
  if [ "$actual" != "$sha" ]; then
    echo "WARN: page snapshot sha256 differs slug=$slug expected=$sha actual=$actual (content check still enforced)"
  fi
done < "$RECIPE_DIR/scripts/pages.tsv"
python3 -I "$HELPER" check-pages --runs "$RECIPE_DIR/scripts/runs.tsv" --pages-dir "$DOWNLOAD_DIR/pages"

# ---------------------------------------------------------------- cells.csv.gz
while IFS=$'\t' read -r run slug size etag sha; do
  case "$run" in ''|'#'*) continue ;; esac
  url="$BASE_URL/$run/${run}_cells.csv.gz"
  out="$DOWNLOAD_DIR/cells/${run}_cells.csv.gz"
  # Object identity: total size and ETag must match the pinned object.
  hdr="$(curl --silent --show-error --location --range 0-0 --max-time 60 --retry 5 \
    --retry-delay 5 --retry-all-errors --user-agent "$UA" --dump-header - --output /dev/null "$url" | tr -d '\r')"
  total="$(printf '%s\n' "$hdr" | sed -n 's#^[Cc]ontent-[Rr]ange: bytes 0-0/\([0-9]*\)$#\1#p' | tail -1)"
  got_etag="$(printf '%s\n' "$hdr" | sed -n 's#^[Ee][Tt]ag: "\(.*\)"$#\1#p' | tail -1)"
  if [ "$total" != "$size" ] || [ "$got_etag" != "$etag" ]; then
    echo "FATAL: object identity mismatch run=$run size=$total (pinned $size) etag=$got_etag (pinned $etag)"
    exit 1
  fi
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    echo "cache_hit run=$run"
  else
    have=0
    [ -f "$out.part" ] && have="$(stat -c %s "$out.part")"
    if [ "$have" -gt "$size" ]; then
      echo "WARN: $out.part larger than object ($have > $size); restarting"
      rm -f "$out.part"; have=0
    fi
    if [ "$have" -lt "$size" ]; then
      echo "fetching run=$run bytes=$size resume_from=$have"
      curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
        --retry-all-errors --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --user-agent "$UA" --output "$out.part" "$url"
    fi
    got="$(stat -c %s "$out.part")"
    if [ "$got" -ne "$size" ]; then
      echo "FATAL: run=$run downloaded $got bytes, expected $size"
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  # Full semantic check: gzip integrity, exact 9-column XOA 1.0.2 header,
  # strictly increasing cell_id, every cell_area on the k*0.04515625 lattice.
  python3 -I "$HELPER" check-file --file "$out" --size "$size" --expected-sha256 "$sha" --run "$run"
done < "$RECIPE_DIR/scripts/runs.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
