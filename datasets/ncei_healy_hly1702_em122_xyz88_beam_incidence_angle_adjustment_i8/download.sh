#!/usr/bin/env bash
# Fetch 24 pinned gzip-compressed raw Kongsberg EM122 .all files (MB-System id
# 58) of USCGC Healy cruise HLY1702 from the public NOAA NCEI multibeam archive
# (anonymous HTTPS Apache directory), plus the MB-System .inf companions of all
# 431 eligible survey lines from the public NOAA NODD bucket
# noaa-dcdb-bathymetry-pds (about 1.5 MB; used to re-derive the depth-stratified
# selection and to cross-check ping counts).
# Every .gz is pinned by size and must pass a full streaming check: gzip
# CRC32/ISIZE, every datagram's length chain, STX, ETX and 16-bit checksum,
# model 122 everywhere, and XYZ88 serial 106 / 432 beams / length 40+20*432,
# monotonic time and ping counter, with the XYZ88 ping count within 1 % of the
# .inf record count. The decompressed .all stream is never written to disk.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
INF_DIR="$DOWNLOAD_DIR/inf"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/em122_xyz88.py"
NCEI="https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1702/multibeam/data/version1/MB/em122/"
S3_INF="https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/healy/HLY1702/multibeam/data/version1/MB/em122/generated/"

mkdir -p "$DOWNLOAD_DIR" "$INF_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$TOOL" selftest

# 1. Live Apache listing (must still show the 431 eligible survey lines).
LISTING="$DOWNLOAD_DIR/em122_listing.html"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 300 \
  --output "$LISTING.part" "$NCEI"
python3 -I "$TOOL" eligible "$LISTING.part" > "$DOWNLOAD_DIR/eligible.txt"
mv "$LISTING.part" "$LISTING"
echo "eligible survey lines: $(wc -l < "$DOWNLOAD_DIR/eligible.txt")"

# 2. MB-System .inf of every eligible line (small text files), fetched in
#    parallel into .part files, then renamed. Existing complete files are kept.
CFG="$DOWNLOAD_DIR/inf_fetch.curlrc"
: > "$CFG"
need=0
while read -r gz; do
  inf="${gz%.gz}.inf"
  [[ -s "$INF_DIR/$inf" ]] && continue
  printf 'url = "%s%s"\noutput = "%s/%s.part"\n' "$S3_INF" "$inf" "$INF_DIR" "$inf" >> "$CFG"
  need=$((need + 1))
done < "$DOWNLOAD_DIR/eligible.txt"
if [[ "$need" -gt 0 ]]; then
  echo "fetching $need .inf files"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --max-time 120 \
    --parallel --parallel-max 8 --config "$CFG"
  for part in "$INF_DIR"/*.inf.part; do
    [[ -e "$part" ]] || continue
    mv "$part" "${part%.part}"
  done
fi
rm -f "$CFG"
# drop .inf files of lines that are not eligible (earlier revisions)
for inf in "$INF_DIR"/*; do
  [[ -e "$inf" ]] || continue
  base="$(basename "$inf")"
  if ! grep -qxF "${base%.inf}.gz" "$DOWNLOAD_DIR/eligible.txt"; then
    echo "removing undeclared leftover inf/$base"
    rm -f "$inf"
  fi
done
# pinned companions of the selected files: size, MD5 and parsed totals
while read -r name size md5 records beams; do
  python3 -I "$TOOL" infcheck "$INF_DIR/$name" --name "$name"
done < <(python3 -I "$TOOL" infs)
# deterministic depth-stratified selection must reproduce the pinned 24 files
python3 -I "$TOOL" select "$LISTING" "$INF_DIR"

# 3. Remove payload leftovers that are not pinned (earlier recipe revisions).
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
