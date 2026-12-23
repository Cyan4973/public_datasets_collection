#!/usr/bin/env bash
# Download a deterministic every-50th subset (202 of 10,083) of the Earthcraft
# Anvil region files, pinned to one Hugging Face dataset commit, with every
# file checked against the published per-region size and SHA-256.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_earthcraft_minecraft_world_surface_heightmap_packed_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

COMMIT="84bfcca658a00d6ff9239ebe5e8697e259e071ce"
BASE="https://huggingface.co/datasets/EricSpencer00/earthcraft/resolve/$COMMIT"
CATALOG_SHA256="28fd0e8668c5411e790fc7fffc095de65a2772e4c933a3193a60931e5f7638f2"
MANIFEST_SHA256="487361a8a0a2ae94c9367174d325e1d342a9306684d316d5711d1ffac7caa301"
REGIONS_SHA256="d379659d98daf5785ab158c070975d5a6515b1a6f976c08d1d47d22d49d50aec"
STRIDE=50
SELECTION_SHA256="77c9289e9cdd1bd7b9bf90ef4fb1f9ccb8047ea3fa34b8ac1331bc6b1a50eae3"
EXPECTED_REGIONS=202
EXPECTED_REGION_BYTES=849752064
UA="openzl-public-datasets-earthcraft/1.0"

mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/region" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

fetch_small() {  # url dest sha256
  local url="$1" dest="$2" sha="$3"
  if [ -s "$dest" ] && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
    echo "cache_hit $(basename "$dest")"
    return 0
  fi
  rm -f "$dest" "$dest.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 600 --max-filesize 20000000 --user-agent "$UA" --output "$dest.part" "$url"
  if ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
    echo "FATAL: SHA-256 mismatch for $url" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
  echo "fetched $(basename "$dest") bytes=$(wc -c < "$dest" | tr -d ' ')"
}

fetch_small "$BASE/catalog.json" "$DOWNLOAD_DIR/meta/catalog.json" "$CATALOG_SHA256"
fetch_small "$BASE/world/manifest.json" "$DOWNLOAD_DIR/meta/manifest.json" "$MANIFEST_SHA256"
fetch_small "$BASE/world/index/regions.json" "$DOWNLOAD_DIR/meta/regions.json" "$REGIONS_SHA256"

SELECTION="$DOWNLOAD_DIR/meta/selection.tsv"
python3 -I "$RECIPE_DIR/scripts/earthcraft_meta.py" select \
  "$DOWNLOAD_DIR/meta/catalog.json" "$DOWNLOAD_DIR/meta/manifest.json" \
  "$DOWNLOAD_DIR/meta/regions.json" "$SELECTION" "$STRIDE" "$SELECTION_SHA256"

n_sel="$(wc -l < "$SELECTION" | tr -d ' ')"
sum_sel="$(awk -F'\t' '{s+=$2} END{printf "%d", s}' "$SELECTION")"
if [ "$n_sel" != "$EXPECTED_REGIONS" ] || [ "$sum_sel" != "$EXPECTED_REGION_BYTES" ]; then
  echo "FATAL: selection has $n_sel regions / $sum_sel bytes, expected $EXPECTED_REGIONS / $EXPECTED_REGION_BYTES" >&2
  exit 1
fi

i=0
while IFS=$'\t' read -r path bytes sha chunks bitmap; do
  i=$((i + 1))
  name="$(basename "$path")"
  dest="$DOWNLOAD_DIR/region/$name"
  if [ -s "$dest" ] && [ "$(wc -c < "$dest" | tr -d ' ')" = "$bytes" ] \
     && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
    echo "[$i/$n_sel] cache_hit $name"
  else
    rm -f "$dest"
    if [ -s "$dest.part" ] && [ "$(wc -c < "$dest.part" | tr -d ' ')" -gt "$bytes" ]; then
      rm -f "$dest.part"
    fi
    if [ ! -s "$dest.part" ] || [ "$(wc -c < "$dest.part" | tr -d ' ')" -lt "$bytes" ]; then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$dest.part" "$BASE/$path"
    fi
    if ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
      echo "FATAL: SHA-256 mismatch for $path (removing partial file)" >&2
      rm -f "$dest.part"
      exit 1
    fi
    mv "$dest.part" "$dest"
    echo "[$i/$n_sel] fetched $name bytes=$bytes chunks=$chunks"
  fi
  python3 -I "$RECIPE_DIR/scripts/earthcraft_meta.py" check-region "$dest" "$bytes" "$sha" "$bitmap"
done < "$SELECTION"

total="$(du -cb "$DOWNLOAD_DIR/region/"*.mca | tail -1 | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID regions=$n_sel region_bytes=$total"
