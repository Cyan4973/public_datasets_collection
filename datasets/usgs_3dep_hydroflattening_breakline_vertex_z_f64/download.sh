#!/usr/bin/env bash
# Fetch the pinned 3DEP hydro-flattening breakline shapefiles (.shp + .shx
# index + .prj coordinate system) listed in sources.tsv from the public USGS
# The National Map bucket (prd-tnm, anonymous S3). Every request carries
# If-Match on the pinned S3 ETag, so a re-staged object fails with 412
# instead of silently changing the payload. Single-part ETags are MD5s and
# are checked. Each shapefile is then validated (magic, version, length,
# pinned shape type, full record walk, .shx record count, .prj metre rule).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_3dep_hydroflattening_breakline_vertex_z_f64"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
FILE_DIR="$DOWNLOAD_DIR/files"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="python3 -I $RECIPE_DIR/scripts/breakline_z.py"
BASE="https://prd-tnm.s3.amazonaws.com"
UA="openzl-public-datasets-usgs-3dep-breakline-download/1.0"
EXPECTED_SOURCES="$(tail -n +2 "$SOURCES" | grep -c .)"
EXPECTED_BYTES="$(awk -F'\t' 'NR==1{for(i=1;i<=NF;i++)c[$i]=i; next} {t+=$c["size"]+$c["shx_size"]+$c["prj_size"]} END{print t}' "$SOURCES")"

mkdir -p "$FILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID sources=$EXPECTED_SOURCES bytes=$EXPECTED_BYTES"

first_key="$(awk -F'\t' 'NR==2{print $1}' "$SOURCES")"
# liveness: one-byte range GET
curl -fsSL --max-time 60 -A "$UA" -r 0-0 -o /dev/null "$BASE/$first_key"

# fetch KEY ETAG SIZE TARGET
fetch() {
  local key="$1" etag="$2" size="$3" target="$4" part="$4.part" have
  if [[ -s "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    return 0
  fi
  have=0
  [[ -f "$part" ]] && have="$(stat -c %s "$part")"
  if (( have > size )); then rm -f "$part"; have=0; fi
  if (( have < size )); then
    curl -fL -C - --retry 10 --retry-delay 5 --connect-timeout 30 \
      --speed-limit 1024 --speed-time 120 -sS -A "$UA" \
      -H "If-Match: \"$etag\"" -o "$part" "$BASE/$key"
  fi
  [[ "$(stat -c %s "$part")" == "$size" ]] || { echo "size mismatch $key" >&2; exit 1; }
  if [[ "$etag" =~ ^[0-9a-f]{32}$ ]]; then
    echo "$etag  $part" | md5sum --check --status || { echo "md5 mismatch $key" >&2; rm -f "$part"; exit 1; }
  fi
  mv "$part" "$target"
}

declare -A KEEP=()
count=0
bytes=0
while IFS=$'\t' read -r -a f; do
  if [[ "${f[0]}" == "key" ]]; then
    declare -A C=(); for i in "${!f[@]}"; do C[${f[$i]}]=$i; done
    continue
  fi
  key="${f[${C[key]}]}"
  name="$($PY local-name --key "$key")"
  stem="${key%.shp}"
  fetch "$key" "${f[${C[etag]}]}" "${f[${C[size]}]}" "$FILE_DIR/$name.shp"
  fetch "$stem.shx" "${f[${C[shx_etag]}]}" "${f[${C[shx_size]}]}" "$FILE_DIR/$name.shx"
  fetch "$stem.prj" "${f[${C[prj_etag]}]}" "${f[${C[prj_size]}]}" "$FILE_DIR/$name.prj"
  $PY validate --sources "$SOURCES" --key "$key" \
    --shp "$FILE_DIR/$name.shp" --shx "$FILE_DIR/$name.shx" --prj "$FILE_DIR/$name.prj"
  KEEP["$name.shp"]=1; KEEP["$name.shx"]=1; KEEP["$name.prj"]=1
  count=$((count + 1))
  bytes=$((bytes + f[${C[size]}] + f[${C[shx_size]}] + f[${C[prj_size]}]))
done < "$SOURCES"

# drop files no longer declared in sources.tsv (e.g. after a selection change)
for p in "$FILE_DIR"/*; do
  [[ -e "$p" ]] || continue
  b="$(basename "$p")"
  if [[ -z "${KEEP[$b]:-}" ]]; then
    echo "removing undeclared file $b"
    rm -f "$p"
  fi
done

[[ "$count" == "$EXPECTED_SOURCES" ]] || { echo "unexpected source count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected bytes $bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID sources=$count bytes=$bytes"
