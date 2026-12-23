#!/usr/bin/env bash
# Fetch the 94 pinned Port of Corpus Christi multibeam sounding GeoParquet files
# (<id>_MB_MLLW_1of1.parquet, ~61 MB total) and their STAC items from the public
# NOAA NODD bucket s3://noaa-ocs-hydrodata-pds (anonymous HTTPS). See README.md.
#
# Validation:
#  * registry entry (awslabs/open-data-registry noaa-ocs-hydrodata.yaml): NODD open-data terms
#  * per survey STAC item Qualified/<id>/<id>.json: id, "Source Institution" ==
#    "Port of Corpus Christi", "Data License Type" == "CC-BY-4.0", survey name/dates,
#    parquet asset href and SHA256 equal to the surveys.tsv pin (any other license -> fail)
#  * per parquet: exact pinned size, sha256 (== STAC asset SHA256) and md5 (== S3 ETag),
#    then a full decode (schema, EPSG:6343 geo metadata, WKB PointZ geometry pages,
#    footer statistics, mm lattice, 0.1 ft lattice share, Z range and sign, ping-order regime) -- invalid payloads are deleted
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_ocs_hydrodata_corpus_christi_mbes_sounding_depth_mllw_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE="https://noaa-ocs-hydrodata-pds.s3.amazonaws.com"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-ocs-hydrodata.yaml"
UA="openzl-public-datasets-noaa-ocs-hydrodata/1.0"
PY="$RECIPE_DIR/scripts/hydro_z.py"

mkdir -p "$DOWNLOAD_DIR/stac" "$DOWNLOAD_DIR/parquet" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Decoder self-test first: never validate payloads with a broken parser.
python3 -I -B "$RECIPE_DIR/scripts/selftest_hydropq.py"

# ----------------------------------------------------------- registry ----
reg="$DOWNLOAD_DIR/noaa-ocs-hydrodata.yaml"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
  --max-filesize 1000000 --user-agent "$UA" --output "$reg.part" "$REGISTRY_URL"
mv "$reg.part" "$reg"
grep -q 'arn:aws:s3:::noaa-ocs-hydrodata-pds' "$reg" || { echo "ERROR: registry entry lost the bucket ARN" >&2; exit 1; }
grep -q 'NOAA data disseminated through NODD are open to the public and can be used as desired' "$reg" || {
  echo "ERROR: registry entry lost the NODD open-data license statement" >&2; exit 1; }
echo "registry_validation=ok"

# ------------------------------------------------------------ surveys ----
n=0
bytes=0
failed=""
while IFS=$'\t' read -r sid start end name project license key size etag sha; do
  case "$sid" in ''|'#'*) continue ;; esac
  n=$((n + 1))

  # STAC item: license and pin check, refreshed every run (small, metadata only)
  stac="$DOWNLOAD_DIR/stac/$sid.json"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors --max-time 60 \
    --max-filesize 200000 --user-agent "$UA" --output "$stac.part" "$BASE/Qualified/$sid/$sid.json"
  if ! python3 -I -B "$PY" check-stac --recipe-dir "$RECIPE_DIR" --survey "$sid" --stac "$stac.part"; then
    rm -f "$stac.part"
    echo "ERROR: STAC item of $sid failed validation" >&2
    exit 1
  fi
  mv "$stac.part" "$stac"

  dest="$DOWNLOAD_DIR/parquet/${sid}_MB_MLLW_1of1.parquet"
  if [ -f "$dest" ] && [ "$(wc -c < "$dest")" -eq "$size" ] && \
     [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$sha" ]; then
    echo "cache_hit $sid ($size bytes)"
  else
    rm -f "$dest"
    part="$dest.part"
    if [ -f "$part" ] && [ "$(wc -c < "$part")" -gt "$size" ]; then rm -f "$part"; fi
    curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((size + 1)) --user-agent "$UA" \
      --output "$part" "$BASE/$key"
    got="$(wc -c < "$part")"
    if [ "$got" -ne "$size" ]; then
      rm -f "$part"
      echo "ERROR: $sid: $got bytes, pinned $size" >&2
      exit 1
    fi
    actual="$(sha256sum "$part" | cut -d' ' -f1)"
    if [ "$actual" != "$sha" ]; then
      rm -f "$part"
      echo "ERROR: $sid: sha256 $actual != pinned $sha" >&2
      exit 1
    fi
    mv "$part" "$dest"
  fi
  # Semantic failures are collected (file deleted) so one run reports every offending survey.
  if ! python3 -I -B "$PY" check-file --recipe-dir "$RECIPE_DIR" --survey "$sid" --parquet "$dest"; then
    rm -f "$dest"
    echo "ERROR: $sid parquet failed semantic validation; removed" >&2
    failed="$failed $sid"
    continue
  fi
  bytes=$((bytes + size))
done < "$RECIPE_DIR/surveys.tsv"

# Drop cached payloads of surveys no longer pinned (e.g. the excluded surveys of earlier runs),
# so the download directory holds only the declared resources.
declare -A pinned=()
while IFS=$'\t' read -r sid _; do
  case "$sid" in ''|'#'*) continue ;; esac
  pinned["$sid"]=1
done < "$RECIPE_DIR/surveys.tsv"
for f in "$DOWNLOAD_DIR"/parquet/*_MB_MLLW_1of1.parquet "$DOWNLOAD_DIR"/stac/*.json; do
  [ -e "$f" ] || continue
  sid="$(basename "$f")"; sid="${sid%%_*}"; sid="${sid%.json}"
  if [ -z "${pinned[$sid]:-}" ]; then
    echo "remove_unpinned $(basename "$f")"
    rm -f "$f"
  fi
done

if [ -n "$failed" ]; then
  echo "ERROR: surveys failing semantic validation:$failed" >&2
  exit 1
fi
if [ "$n" -ne 94 ]; then
  echo "ERROR: surveys.tsv lists $n surveys, expected 94" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID surveys=$n parquet_bytes=$bytes"
