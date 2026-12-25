#!/usr/bin/env bash
# Fetch only the declared byte ranges of 48 pinned STOFS-3D-Atlantic daily
# hotstart files (stofs_3d_atl.YYYYMMDD/rerun/stofs_3d_atl.t12z.restart.nc,
# 24,962,763,195 bytes each) from the public NOAA NODD bucket
# noaa-nos-stofs3d-pds.  Anonymous HTTPS only.  Per object:
#   1. a ListObjectsV2 request (prefix = exact key) must show the pinned
#      key, size and ETag (sources.tsv, itself pinned by SHA-256);
#   2. the first 64 KiB (HDF5 superblock + all object headers) is fetched with
#      If-Match: <pinned ETag> and parsed: dfv must be a contiguous,
#      unfiltered little-endian float64 (2926236, 49) array of 1,147,084,512
#      bytes; its address is taken from the header, never hard-coded;
#   3. the slab of 20,000 whole node profiles is fetched as one byte range
#      (addr + 392*n0 .. addr + 392*(n0+20000) - 1, 7,840,000 bytes), again
#      with If-Match, resumable by re-requesting the missing tail of the
#      .part file, and accepted only at its exact byte length;
#   4. every slab is checked against the value policy (finite, inside the
#      SCHISM [1e-6, 1.0] diffusivity bounds, not constant / floor-dominated).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="noaa_stofs3d_atl_schism_hotstart_vertical_eddy_viscosity_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://noaa-nos-stofs3d-pds.s3.amazonaws.com"
SOURCES="$RECIPE_DIR/sources.tsv"
PY="$RECIPE_DIR/scripts/stofs3d_dfv.py"
UA="openzl-public-datasets-noaa-stofs3d/1.0"
HEADER_BYTES=65536
MAX_ATTEMPTS=8

mkdir -p "$DOWNLOAD_DIR/listings" "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/slabs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

export PYTHONDONTWRITEBYTECODE=1
python3 -I "$RECIPE_DIR/scripts/selftest.py"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$DOWNLOAD_DIR"/listings/*.xml
fi

fsize() { if [ -f "$1" ]; then stat -c %s "$1"; else echo 0; fi; }

# 1. Listings: one small ListObjectsV2 request per pinned object.
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _k day key _size _etag _slot _n0 _cnt; do
  out="$DOWNLOAD_DIR/listings/${day//-/}.xml"
  [ -s "$out" ] && continue
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors --max-time 120 \
    --user-agent "$UA" --output "$out.part" \
    "$BASE_URL/?list-type=2&prefix=$key"
  mv "$out.part" "$out"
done
python3 -I "$PY" check-listings --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"

# 2. Liveness: one-byte range GET of the first pinned object.
first_key="$(sed -n '2p' "$SOURCES" | cut -f3)"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BASE_URL/$first_key"
echo "liveness=ok"

# Range fetch with manual resume: appends the missing tail of $out.part until
# it holds exactly (end - start + 1) bytes.  Requires HTTP 206 and refuses any
# body larger than the requested range (guards against a server ignoring Range).
fetch_range() {
  local key="$1" etag="$2" start="$3" end="$4" out="$5"
  local want=$((end - start + 1)) part="$out.part" chunk="$out.chunk" have code attempt
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have="$(fsize "$part")"
    if [ "$have" -gt "$want" ]; then
      echo "discarding oversize $part ($have > $want)"
      rm -f "$part"; have=0
    fi
    [ "$have" -eq "$want" ] && break
    rm -f "$chunk"
    code="$(curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want - have + 1)) \
      --header "If-Match: \"$etag\"" \
      --range "$((start + have))-$end" \
      --user-agent "$UA" --output "$chunk" --write-out '%{http_code}' \
      "$BASE_URL/$key")" || echo "curl failure (attempt $attempt) for $(basename "$out"); resuming"
    if [ -f "$chunk" ]; then
      if [ "${code:-000}" = "206" ] || [ "${code:-000}" = "000" ]; then
        cat "$chunk" >> "$part"
      else
        echo "unexpected HTTP status ${code:-none} for $(basename "$out"); dropping chunk"
      fi
      rm -f "$chunk"
    fi
  done
  have="$(fsize "$part")"
  if [ "$have" -ne "$want" ]; then
    echo "FATAL: $(basename "$out") has $have bytes, expected $want" >&2
    return 1
  fi
  mv "$part" "$out"
}

# 3. Header prefixes (superblock + every object header; dfv metadata ends near byte 22,575).
tail -n +2 "$SOURCES" | while IFS=$'\t' read -r _k day key _size etag _slot _n0 _cnt; do
  out="$DOWNLOAD_DIR/headers/${day//-/}.h5head"
  if [ "$(fsize "$out")" = "$HEADER_BYTES" ]; then
    continue
  fi
  rm -f "$out"
  fetch_range "$key" "$etag" 0 $((HEADER_BYTES - 1)) "$out"
done
python3 -I "$PY" check-headers --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"

# 4. Node slabs (byte ranges derived from each file's own header).
plan="$DOWNLOAD_DIR/plan.tsv"
python3 -I "$PY" plan --sources "$SOURCES" --downloads "$DOWNLOAD_DIR" > "$plan"
echo "slabs to fetch: $(wc -l < "$plan")"
while IFS=$'\t' read -r day key etag start end out; do
  echo "[$(date -Is)] $day bytes $start-$end -> $(basename "$out")"
  fetch_range "$key" "$etag" "$start" "$end" "$out"
done < "$plan"
rm -f "$plan"

# 5. Semantic check of every header + slab.
python3 -I "$PY" check-downloads --sources "$SOURCES" --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
