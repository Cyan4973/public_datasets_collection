#!/usr/bin/env bash
# Fetch the 20 pinned HRSL v1.5 general-population COG tiles (whole files,
# resumable), plus the AWS Open Data registry entry (license) and the
# hrsl_general-latest.vrt mosaic that names the current v1.5 tiles.
#
# Validation: per-file HEAD must report the pinned Content-Length and ETag
# before fetching; the fetched size must match; then scripts/hrsl.py
# check-download parses each file's IFD0 and asserts 1-arcsecond, 256x256
# Deflate tiles, BitsPerSample=64, SampleFormat=3, Predictor=1, NoData=nan,
# and that the IFD0 tile table matches the pinned probe. SHA-256 of every
# file is recorded in downloads/<id>/sha256.tsv and enforced by build/verify.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="dataforgood_hrsl_v15_population_density_f64"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
TILE_DIR="$DOWNLOAD_DIR/tiles"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/dataforgood-fb-hrsl.yaml"
VRT_URL="https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/hrsl_general-latest.vrt"
VRT_SHA256="8b14b44ae50e2fcd0ebb99782c563e221e0fcef66e1dac6fe31b13745afd076e"
EXPECTED_FILES=20
EXPECTED_BYTES=827946593

mkdir -p "$TILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# License evidence: AWS Open Data registry entry must still state CC BY 4.0.
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" \
  -o "$DOWNLOAD_DIR/dataforgood-fb-hrsl.yaml.part" "$REGISTRY_URL"
if ! grep -q "creativecommons.org/licenses/by/4.0" "$DOWNLOAD_DIR/dataforgood-fb-hrsl.yaml.part"; then
  echo "FATAL: registry entry no longer states CC BY 4.0" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/dataforgood-fb-hrsl.yaml.part" "$DOWNLOAD_DIR/dataforgood-fb-hrsl.yaml"

# Mosaic VRT (provenance of the v1.5 file names). Drift is reported, not fatal:
# the tiles themselves are pinned by name, size and ETag.
curl -fsSL --retry 5 --retry-delay 5 --max-time 300 -A "$UA" \
  -o "$DOWNLOAD_DIR/hrsl_general-latest.vrt.part" "$VRT_URL"
grep -q 'dataType="Float64"' "$DOWNLOAD_DIR/hrsl_general-latest.vrt.part" || { echo "FATAL: VRT is not a Float64 mosaic" >&2; exit 1; }
mv "$DOWNLOAD_DIR/hrsl_general-latest.vrt.part" "$DOWNLOAD_DIR/hrsl_general-latest.vrt"
got_vrt="$(sha256sum "$DOWNLOAD_DIR/hrsl_general-latest.vrt" | cut -d' ' -f1)"
if [[ "$got_vrt" != "$VRT_SHA256" ]]; then
  echo "WARN: hrsl_general-latest.vrt changed upstream (sha256 $got_vrt); pinned tiles are still used"
fi

count=0
bytes=0
while IFS=$'\t' read -r tile_key file_name url size etag last_modified _rest; do
  [[ "$tile_key" != "tile_key" ]] || continue
  if ! grep -q "<SourceFilename relativeToVRT=\"1\">v1.5/$file_name</SourceFilename>" "$DOWNLOAD_DIR/hrsl_general-latest.vrt"; then
    echo "WARN: $file_name is no longer referenced by hrsl_general-latest.vrt"
  fi
  target="$TILE_DIR/$file_name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "cache_hit $file_name bytes=$size"
  else
    head_out="$(curl -fsSI --retry 5 --retry-delay 5 --max-time 60 -A "$UA" "$url" | tr -d '\r')"
    h_len="$(printf '%s\n' "$head_out" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
    h_etag="$(printf '%s\n' "$head_out" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
    if [[ "$h_len" != "$size" || "$h_etag" != "$etag" ]]; then
      echo "FATAL: $file_name upstream changed (length=$h_len etag=$h_etag; pinned $size $etag)" >&2
      exit 1
    fi
    ok=0
    for attempt in 1 2 3 4 5; do
      echo "fetch $file_name bytes=$size attempt=$attempt"
      if curl -fL -sS -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --speed-limit 1024 --speed-time 120 -A "$UA" -o "$target.part" "$url"; then
        if [[ "$(stat -c %s "$target.part")" == "$size" ]]; then ok=1; break; fi
      fi
      got="$(stat -c %s "$target.part" 2>/dev/null || echo 0)"
      echo "WARN: $file_name has $got of $size bytes"
      if (( got > size )); then rm -f "$target.part"; fi
      sleep $((attempt * 5))
    done
    [[ "$ok" == 1 ]] || { echo "FATAL: could not fetch $file_name" >&2; exit 1; }
    mv "$target.part" "$target"
  fi
  count=$((count + 1))
  bytes=$((bytes + size))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "FATAL: file count $count != $EXPECTED_FILES" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "FATAL: byte total $bytes != $EXPECTED_BYTES" >&2; exit 1; }

python3 -I "$RECIPE_DIR/scripts/hrsl.py" check-download \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
