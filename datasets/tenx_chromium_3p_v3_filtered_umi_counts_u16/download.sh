#!/usr/bin/env bash
# Fetch the pinned 10x Genomics Chromium 3' v3/v3.1 filtered_feature_bc_matrix
# tarballs (scripts/libraries.tsv) plus the raw Wayback snapshots of their
# dataset pages (scripts/pages.tsv), which carry the CC BY 4.0 statement.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="tenx_chromium_3p_v3_filtered_umi_counts_u16"
BASE_URL="https://cf.10xgenomics.com/samples/cell-exp"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-tenx-umi/1.0"
HELPER="$RECIPE_DIR/scripts/tenx_umi.py"

mkdir -p "$DOWNLOAD_DIR/matrices" "$DOWNLOAD_DIR/pages" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# ---------------------------------------------------------------- license pages
while IFS=$'\t' read -r slug ts sha; do
  case "$slug" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/pages/$slug.html"
  if [ ! -s "$out" ]; then
    curl --fail --silent --show-error --location --compressed --retry 6 --retry-delay 10 \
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
# Fatal unless every library's page states CC BY 4.0, links the exact tarball
# URL, and names the Cell Ranger version.
python3 -I "$HELPER" check-pages --scripts "$RECIPE_DIR/scripts" --pages-dir "$DOWNLOAD_DIR/pages"

# ---------------------------------------------------------------- matrices
while IFS=$'\t' read -r lib ver slug size etag sha; do
  case "$lib" in ''|'#'*) continue ;; esac
  name="${lib}_filtered_feature_bc_matrix.tar.gz"
  url="$BASE_URL/$ver/$lib/$name"
  out="$DOWNLOAD_DIR/matrices/$name"
  # Object identity: total size and ETag must match the pinned object.
  hdr="$(curl --silent --show-error --location --range 0-0 --max-time 60 --retry 5 \
    --retry-delay 5 --retry-all-errors --user-agent "$UA" --dump-header - --output /dev/null "$url" | tr -d '\r')"
  total="$(printf '%s\n' "$hdr" | sed -n 's#^[Cc]ontent-[Rr]ange: bytes 0-0/\([0-9]*\)$#\1#p' | tail -1)"
  got_etag="$(printf '%s\n' "$hdr" | sed -n 's#^[Ee][Tt]ag: "\(.*\)"$#\1#p' | tail -1)"
  if [ "$total" != "$size" ] || [ "$got_etag" != "$etag" ]; then
    echo "FATAL: object identity mismatch lib=$lib size=$total (pinned $size) etag=$got_etag (pinned $etag)"
    exit 1
  fi
  if [ -s "$out" ] && [ "$(stat -c %s "$out")" -eq "$size" ]; then
    echo "cache_hit lib=$lib"
  else
    echo "fetching lib=$lib bytes=$size url=$url"
    if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then rm -f "$out.part"; fi
    [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -eq "$size" ] || curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" --output "$out.part" "$url"
    got="$(stat -c %s "$out.part")"
    if [ "$got" -ne "$size" ]; then
      echo "FATAL: lib=$lib got $got bytes, expected $size"
      exit 1
    fi
    mv "$out.part" "$out"
  fi
  # Semantic check: full gzip integrity, the three expected members,
  # Matrix Market coordinate-integer header, dims vs features/barcodes,
  # >= 20,000 Gene Expression features, pinned sha256 when present.
  python3 -I "$HELPER" check-tar --tar "$out" --lib "$lib" --ver "$ver" --expected-sha256 "$sha"
done < "$RECIPE_DIR/scripts/libraries.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
