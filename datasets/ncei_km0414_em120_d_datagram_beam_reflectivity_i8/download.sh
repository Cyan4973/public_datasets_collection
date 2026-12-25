#!/usr/bin/env bash
# Fetch the 435 selected gzip-compressed raw Kongsberg/Simrad EM120 files
# (MB-System id 56, MBF_EM300RAW) of R/V Kilo Moana cruise KM0414 from the
# public NOAA NCEI multibeam archive (anonymous HTTPS Apache directory), plus
# the 437 MB-System .inf companions from the public NOAA NODD bucket
# noaa-dcdb-bathymetry-pds (they drive the selection rule and the ping-count
# cross-check). Every .gz is pinned by exact byte count and must pass a full
# streaming check before it is renamed into place: gzip CRC32/ISIZE, the
# datagram length/STX/ETX chain (bounded resync), model 120 on every
# valid-checksum datagram, 'D' datagram structure (length = 32 + 16*Nv). The
# decompressed stream is never written to disk. The 12 em1002-* files of the
# same directory are never fetched.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="ncei_km0414_em120_d_datagram_beam_reflectivity_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
INF_DIR="$DOWNLOAD_DIR/inf"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/km0414_em120.py"
NCEI="https://data.ngdc.noaa.gov/platforms/ocean/ships/kilo_moana/KM0414/multibeam/data/version1/MB/"

mkdir -p "$DOWNLOAD_DIR" "$INF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$TOOL" selftest

# 1. Live Apache listing: every pinned em120 file must still be listed with a
#    human-readable size consistent with its pinned byte count.
LISTING="$DOWNLOAD_DIR/km0414_mb_listing.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 \
  --output "$LISTING.part" "$NCEI"
python3 -I "$TOOL" listing "$LISTING.part"
mv "$LISTING.part" "$LISTING"

# 2. MB-System .inf companions (437 small text files pinned by size and MD5 =
#    single-part S3 ETag). Fetched in parallel; invalid leftovers are deleted
#    and fetched again. The selection rule is then re-derived from them.
for attempt in 1 2 3 4; do
  CFG="$DOWNLOAD_DIR/inf_fetch.curlrc"
  python3 -I "$TOOL" infmissing "$INF_DIR" > "$CFG"
  if [[ ! -s "$CFG" ]]; then
    break
  fi
  echo "fetching $(grep -c '^url' "$CFG") .inf files (attempt $attempt)"
  curl --parallel --parallel-max 8 --fail --silent --show-error --location --retry 5 --retry-delay 5 \
    --max-time 120 --config "$CFG" || echo "some .inf transfers failed; retrying"
done
rm -f "$DOWNLOAD_DIR/inf_fetch.curlrc"
python3 -I "$TOOL" infcheck "$INF_DIR"

# 3. Remove leftovers that are not selected (earlier recipe revisions).
mapfile -t SELECTED < <(python3 -I "$TOOL" files | awk '{print $1}')
declare -A KEEP=()
for name in "${SELECTED[@]}"; do KEEP["$name"]=1; done
for stale in "$DOWNLOAD_DIR"/*.gz "$DOWNLOAD_DIR"/*.gz.part; do
  [[ -e "$stale" ]] || continue
  base="$(basename "$stale" .part)"
  if [[ -z "${KEEP[$base]:-}" ]]; then
    echo "removing undeclared leftover $(basename "$stale")"
    rm -f "$stale"
  fi
done

# 4. Selected payloads: resumable whole-file transfers into .part, then exact
#    size and full streaming validation, then rename. A renamed file has
#    passed validation; build.sh re-decodes it (gzip CRC included) anyway.
total=0
count=0
while read -r name size; do
  target="$DOWNLOAD_DIR/$name"
  count=$((count + 1))
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    total=$((total + size))
    continue
  fi
  rm -f "$target"
  part="$target.part"
  if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
    rm -f "$part"
  fi
  if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
    echo "[$(date -Is)] fetching $count/${#SELECTED[@]} $name ($size bytes)"
    curl --fail --location --silent --show-error -C - --retry 10 --retry-delay 5 \
      --speed-limit 1024 --speed-time 120 --output "$part" "$NCEI$name"
  fi
  actual="$(stat -c %s "$part")"
  if [[ "$actual" != "$size" ]]; then
    echo "size mismatch for $name: $actual != $size" >&2
    exit 1
  fi
  if ! python3 -I "$TOOL" check "$part" --name "$name"; then
    rm -f "$part"
    echo "validation failed for $name; removed the file so a re-run fetches it again" >&2
    exit 1
  fi
  mv "$part" "$target"
  total=$((total + size))
done < <(python3 -I "$TOOL" files)

echo "selected payload bytes: $total in $count files"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
