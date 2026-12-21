#!/usr/bin/env bash
# Fetch, by HTTP byte range, only the parts of the Luke MS-NFI 2023 pine
# stem-and-bark biomass GeoTIFF (bm_manty_runkokuori_vmi1x_1923.tif, 2.99 GB)
# needed for the 43 pinned TM35 1:50 000 map sheets, plus README-2023.txt
# (licence and value semantics).
#
#  1. HEAD: Content-Length / Last-Modified / ETag must match the pinned values.
#  2. README-2023.txt: size + SHA-256 pinned (a change means licence re-review).
#  3. Bytes 0..131071 (TIFF header, full-resolution IFD, TileOffsets and
#     TileByteCounts arrays): SHA-256 pinned.
#  4. scripts/msnfi.py plan: re-derives the sheet selection from the header
#     metadata (must equal scripts/sheets.tsv) and lists the 138 same-row tile
#     runs (~534 MB) covering the sheets.
#  5. Each run is fetched with curl -r into runs/<name>.part, size-checked and
#     renamed; complete runs are skipped on re-runs.
#  6. scripts/msnfi.py check-downloads: every tile must start with an LZW Clear
#     code and carry its GDAL size leader; the last tile of every run must
#     LZW-decode to exactly 512*512*2 bytes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="luke_msnfi_pine_stem_bark_biomass_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://www.nic.funet.fi/index/geodata/luke/vmi/2023"
TIF_URL="$BASE_URL/bm_manty_runkokuori_vmi1x_1923.tif"
README_URL="$BASE_URL/README-2023.txt"
TIF_SIZE=2992650893
TIF_LAST_MODIFIED="Tue, 05 Aug 2025 06:47:26 GMT"
TIF_ETAG='"b2603a8d-63b9898ddbb80"'
README_SIZE=23090
README_SHA256="860e82bb05b4df933f9953ee91c061dbd50097367b4d9dca72f26856c7ce7dd5"
HEADER_SHA256="854f734a29f4528e82af15bab795453e4e62c235c2974511216f403831bc3832"
UA="openzl-public-datasets-luke-msnfi/1.0"
PY="$RECIPE_DIR/scripts/msnfi.py"

mkdir -p "$DOWNLOAD_DIR/runs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

CURL=(curl --fail --silent --show-error --location --retry 10 --retry-delay 5
      --retry-all-errors --connect-timeout 60 --user-agent "$UA")

# 1. Pin the upstream object.
hdrs="$("${CURL[@]}" --head --max-time 120 "$TIF_URL" | tr -d '\r')"
len="$(printf '%s\n' "$hdrs" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
lm="$(printf '%s\n' "$hdrs" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
etag="$(printf '%s\n' "$hdrs" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}')"
echo "HEAD content-length=$len last-modified=$lm etag=$etag"
if [ "$len" != "$TIF_SIZE" ] || [ "$lm" != "$TIF_LAST_MODIFIED" ] || [ "$etag" != "$TIF_ETAG" ]; then
  echo "FATAL: upstream GeoTIFF changed (want size=$TIF_SIZE last-modified=$TIF_LAST_MODIFIED etag=$TIF_ETAG)" >&2
  exit 1
fi

# 2. README (licence, sentinel codes, TM35 delivery division).
"${CURL[@]}" --max-time 300 --max-filesize 100000 --output "$DOWNLOAD_DIR/README-2023.txt.part" "$README_URL"
mv "$DOWNLOAD_DIR/README-2023.txt.part" "$DOWNLOAD_DIR/README-2023.txt"
got="$(sha256sum "$DOWNLOAD_DIR/README-2023.txt" | cut -d' ' -f1)"
if [ "$(stat -c %s "$DOWNLOAD_DIR/README-2023.txt")" != "$README_SIZE" ] || [ "$got" != "$README_SHA256" ]; then
  echo "FATAL: README-2023.txt changed (sha256 $got); re-review the licence" >&2
  exit 1
fi

# 3. TIFF header + full-resolution tile arrays.
hdr="$DOWNLOAD_DIR/header_0_131071.bin"
if [ ! -f "$hdr" ] || [ "$(sha256sum "$hdr" | cut -d' ' -f1)" != "$HEADER_SHA256" ]; then
  "${CURL[@]}" --max-time 300 --max-filesize 200000 --range 0-131071 --output "$hdr.part" "$TIF_URL"
  mv "$hdr.part" "$hdr"
fi
got="$(sha256sum "$hdr" | cut -d' ' -f1)"
if [ "$got" != "$HEADER_SHA256" ]; then
  echo "FATAL: TIFF header SHA-256 $got != pinned $HEADER_SHA256" >&2
  exit 1
fi

# 4. Byte-range plan from the header metadata and the pinned sheet list.
python3 "$PY" plan --downloads "$DOWNLOAD_DIR" --out "$DOWNLOAD_DIR/plan.tsv"

# 5. Tile runs.
nruns=0; fetched=0
while IFS=$'\t' read -r name start end; do
  [ -n "$name" ] || continue
  nruns=$((nruns + 1))
  want=$((end - start + 1))
  out="$DOWNLOAD_DIR/runs/$name"
  if [ -f "$out" ] && [ "$(stat -c %s "$out")" = "$want" ]; then
    continue
  fi
  rm -f "$out"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    rm -f "$out.part"
    "${CURL[@]}" --speed-limit 1024 --speed-time 120 --max-filesize $((want + 4096)) \
      --range "$start-$end" --output "$out.part" "$TIF_URL" < /dev/null \
      || echo "curl exited non-zero for $name (attempt $attempt)"
    have="$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
    if [ "$have" = "$want" ]; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    echo "run=$name incomplete: have=$have want=$want"
    sleep 5
  done
  if [ "$ok" != "1" ]; then
    echo "FATAL: could not fetch run $name ($start-$end)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "[$(date -Is)] run=$name bytes=$want ($fetched fetched, $nruns seen)"
done < "$DOWNLOAD_DIR/plan.tsv"
echo "runs=$nruns fetched_this_run=$fetched"

# 6. Semantic validation of the fetched tile streams.
python3 "$PY" check-downloads --downloads "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
