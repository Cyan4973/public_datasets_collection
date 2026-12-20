#!/usr/bin/env bash
# Download the 30 pinned G-LiHT <campaign>_CHM.tar.gz archives listed in
# sources.tsv (one per campaign, 442,335,657 bytes total) from the single
# public NASA GSFC server glihtdata.gsfc.nasa.gov, anonymously, with resumable
# curl transfers paced between requests.
#
# Per archive: HEAD must still report the pinned Content-Length and ETag; the
# transfer resumes into <file>.part (curl -C -, stall-based abort, no
# --max-time); the payload must have the pinned size, the pinned gzip trailer
# (CRC32 + ISIZE of the uncompressed tar, read from the server at authoring
# time), decompress completely with valid CRC, and every
# <campaign>_l<L>s<S>_CHM.tif member must parse as a classic little-endian
# one-band uncompressed float32 TIFF (scripts/gliht_chm.py validate-tar).
# The SHA-256 of each accepted archive is recorded in download_plan.tsv and
# re-checked by build.sh and verify.sh.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_gliht_lidar_canopy_height_model_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-gliht-chm/1.0"
PACE_SECONDS="${GLIHT_PACE_SECONDS:-2}"
TOOL="$RECIPE_DIR/scripts/gliht_chm.py"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

PLAN="$DOWNLOAD_DIR/download_plan.tsv"
PLAN_NEW="$PLAN.new"
printf 'campaign\tsize_bytes\tsha256\tetag\tgzip_crc32\tgzip_isize\n' > "$PLAN_NEW"

plan_sha() {  # recorded sha256 for campaign from a previous run, if any
  [ -f "$PLAN" ] || return 0
  awk -F'\t' -v c="$1" 'NR>1 && $1==c {print $3}' "$PLAN"
}

n=0
total=0
while IFS=$'\t' read -r -u 3 stratum campaign url size etag last_modified crc isize; do
  [ "$stratum" = "stratum" ] && continue
  [ -n "$campaign" ] || continue
  n=$((n + 1))
  dest="$DOWNLOAD_DIR/${campaign}_CHM.tar.gz"
  case "$url" in
    "https://glihtdata.gsfc.nasa.gov/files/G-LiHT/${campaign}/lidar/geotiff/${campaign}_CHM.tar.gz") ;;
    *) echo "FATAL: unexpected URL for $campaign: $url" >&2; exit 1 ;;
  esac

  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    prev="$(plan_sha "$campaign")"
    actual="$(sha256sum "$dest" | cut -d' ' -f1)"
    if [ -n "$prev" ] && [ "$prev" = "$actual" ]; then
      echo "cache_hit [$n] $campaign size=$size sha256=$actual"
      printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$campaign" "$size" "$actual" "$etag" "$crc" "$isize" >> "$PLAN_NEW"
      total=$((total + size))
      continue
    fi
    python3 -I "$TOOL" validate-tar --tar "$dest" --campaign "$campaign" --crc "$crc" --isize "$isize"
    echo "revalidated [$n] $campaign size=$size sha256=$actual"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$campaign" "$size" "$actual" "$etag" "$crc" "$isize" >> "$PLAN_NEW"
    total=$((total + size))
    continue
  fi

  # Upstream identity check before transferring.
  hdr="$(curl -sS -I -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
           --user-agent "$UA" "$url" | tr -d '\r')"
  status="$(printf '%s\n' "$hdr" | awk '/^HTTP\//{s=$2} END{print s}')"
  rsize="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  retag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
  if [ "$status" != "200" ] || [ "$rsize" != "$size" ] || [ "$retag" != "$etag" ]; then
    echo "FATAL: $campaign upstream changed: status=$status size=$rsize etag=$retag (pinned size=$size etag=$etag)" >&2
    exit 1
  fi

  part="$dest.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
    rm -f "$part"
  fi
  echo "[$(date -Is)] fetch [$n] $campaign bytes=$size"
  curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    -o "$part" "$url"
  got="$(stat -c %s "$part")"
  if [ "$got" != "$size" ]; then
    echo "FATAL: $campaign size $got != pinned $size" >&2
    rm -f "$part"
    exit 1
  fi
  if ! python3 -I "$TOOL" validate-tar --tar "$part" --campaign "$campaign" --crc "$crc" --isize "$isize"; then
    echo "FATAL: $campaign failed semantic validation; removing payload" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$dest"
  actual="$(sha256sum "$dest" | cut -d' ' -f1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$campaign" "$size" "$actual" "$etag" "$crc" "$isize" >> "$PLAN_NEW"
  total=$((total + size))
  echo "ok [$n] $campaign sha256=$actual"
  sleep "$PACE_SECONDS"
done 3< "$RECIPE_DIR/sources.tsv"

expected="$(awk -F'\t' 'NR>1 && $2!="" {s+=$4; c++} END{print c" "s}' "$RECIPE_DIR/sources.tsv")"
if [ "$expected" != "$n $total" ]; then
  echo "FATAL: downloaded $n archives / $total bytes, expected $expected" >&2
  exit 1
fi
mv "$PLAN_NEW" "$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID archives=$n bytes=$total"
