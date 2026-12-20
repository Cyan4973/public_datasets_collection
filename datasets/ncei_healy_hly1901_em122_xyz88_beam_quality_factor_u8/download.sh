#!/usr/bin/env bash
# Fetch 22 pinned gzip-compressed raw Kongsberg EM122 .all files (MB-System id
# 58) of USCGC Healy cruise HLY1901 from the public NOAA NCEI multibeam archive
# (anonymous HTTPS Apache directory), plus their 22 MB-System .inf companions
# from the public NOAA NODD bucket noaa-dcdb-bathymetry-pds (for ping-count
# cross-checks). Every .gz is pinned by size and must pass a full streaming
# check: gzip CRC32/ISIZE, every datagram's length chain, STX, ETX and 16-bit
# checksum, model 122 everywhere, and XYZ88 serial 106 / 432 beams / length
# 40+20*432, with the XYZ88 ping count within 1 % of the .inf record count.
# The decompressed .all stream is never written to disk.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
INF_DIR="$DOWNLOAD_DIR/inf"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/em122_xyz88.py"
NCEI="https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1901/multibeam/data/version1/MB/em122/"
S3_INF="https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/healy/HLY1901/multibeam/data/version1/MB/em122/generated/"

mkdir -p "$DOWNLOAD_DIR" "$INF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$TOOL" selftest

# 1. Live Apache listing: the deterministic selection rule (numbered lines
#    >= 5 MiB, every 18th) must still reproduce the pinned 22 names.
LISTING="$DOWNLOAD_DIR/em122_listing.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 \
  --output "$LISTING.part" "$NCEI"
python3 -I "$TOOL" listing "$LISTING.part"
mv "$LISTING.part" "$LISTING"

# 2. MB-System .inf companions (small; pinned by size, MD5 and parsed totals).
while read -r name size md5 records beams; do
  target="$INF_DIR/$name"
  if [[ -f "$target" ]] && python3 -I "$TOOL" infcheck "$target" --name "$name" >/dev/null 2>&1; then
    echo "validated existing $name"
    continue
  fi
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
    --output "$target.part" "$S3_INF$name"
  python3 -I "$TOOL" infcheck "$target.part" --name "$name"
  mv "$target.part" "$target"
done < <(python3 -I "$TOOL" infs)

# 3. Remove leftovers that are not pinned (earlier recipe revisions).
mapfile -t PINNED < <(python3 -I "$TOOL" files | awk '{print $1}')
for stale in "$DOWNLOAD_DIR"/*.gz "$DOWNLOAD_DIR"/*.gz.part; do
  [[ -e "$stale" ]] || continue
  base="$(basename "$stale" .part)"
  keep=0
  for name in "${PINNED[@]}"; do
    if [[ "$base" == "$name" ]]; then keep=1; break; fi
  done
  if [[ "$keep" == 0 ]]; then
    echo "removing undeclared leftover $(basename "$stale")"
    rm -f "$stale"
  fi
done

# 4. Pinned payloads: resumable whole-file transfers into .part, then size and
#    full streaming datagram validation, then rename. A renamed file has passed
#    validation; build.sh re-decodes it (gzip CRC included) anyway.
total=0
while read -r name size; do
  target="$DOWNLOAD_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "present $name ($size bytes)"
  else
    rm -f "$target"
    part="$target.part"
    if [[ -f "$part" && "$(stat -c %s "$part")" -gt "$size" ]]; then
      rm -f "$part"
    fi
    if [[ ! -f "$part" || "$(stat -c %s "$part")" -lt "$size" ]]; then
      echo "[$(date -Is)] fetching $name ($size bytes)"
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
  fi
  total=$((total + size))
done < <(python3 -I "$TOOL" files)

echo "pinned payload bytes: $total"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
