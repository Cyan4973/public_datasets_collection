#!/usr/bin/env bash
# Fetch the license evidence and the 84 pinned IBL _ibl_wheel.position NPY files
# listed in sources.tsv (key, size, ETag) from the public AWS Open Data bucket.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ibl_bwm_wheel_encoder_position_rad_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BUCKET_URL="https://ibl-brain-wide-map-public.s3.amazonaws.com"
LICENSE_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ibl-brain-wide-map.yaml"
SOURCES="$RECIPE_DIR/sources.tsv"
TOOL="$RECIPE_DIR/scripts/ibl_wheel.py"
UA="openzl-public-datasets-ibl-wheel/1.0"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/npy" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$TOOL" selftest

# --- license evidence (small; refreshed every run)
lic="$DOWNLOAD_DIR/license/ibl-brain-wide-map.yaml"
curl -fsSL --retry 5 --retry-delay 2 --max-time 120 --user-agent "$UA" -o "$lic.part" "$LICENSE_URL"
mv "$lic.part" "$lic"
grep -q "CC-BY 4.0" "$lic" || { echo "license YAML no longer states CC-BY 4.0" >&2; exit 1; }
grep -q "arn:aws:s3:::ibl-brain-wide-map-public" "$lic" || { echo "license YAML no longer names the bucket" >&2; exit 1; }
echo "license ok: $(grep -m1 -i '^License' "$lic")"

# --- pinned NPY files
n_total=0; n_fetched=0; bytes=0
while IFS=$'\t' read -r order lab subject date number key size etag modified; do
  [ "$order" = "order" ] && continue
  n_total=$((n_total + 1))
  rel="${key#data/}"
  dest="$DOWNLOAD_DIR/npy/$rel"
  mkdir -p "$(dirname "$dest")"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$size" ] && [ -f "$dest.ok" ] && [ "$(cat "$dest.ok")" = "$etag" ]; then
    bytes=$((bytes + size))
    continue
  fi
  rm -f "$dest" "$dest.ok"
  echo "[$(date -Is)] fetch $order/84 $key ($size bytes)"
  if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -ge "$size" ]; then
    # a complete .part from an interrupted run: re-read only the headers
    curl -fsSI --retry 5 --retry-delay 2 --max-time 120 --user-agent "$UA" \
      -o "$dest.headers" "$BUCKET_URL/$key"
  else
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -D "$dest.headers" -o "$dest.part" "$BUCKET_URL/$key"
  fi
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$size" ]; then
    echo "size mismatch for $key: got $got expected $size" >&2; rm -f "$dest.part"; exit 1
  fi
  hdr_etag="$(tr -d '\r' < "$dest.headers" | awk 'tolower($1)=="etag:"{e=$2} END{gsub(/"/,"",e); print e}')"
  if [ "$hdr_etag" != "$etag" ]; then
    echo "ETag changed for $key: got $hdr_etag expected $etag" >&2; rm -f "$dest.part"; exit 1
  fi
  if [[ "$etag" =~ ^[0-9a-f]{32}$ ]]; then
    md5="$(md5sum "$dest.part" | cut -d' ' -f1)"
    if [ "$md5" != "$etag" ]; then
      echo "MD5 mismatch for $key: $md5 != $etag" >&2; rm -f "$dest.part"; exit 1
    fi
  fi
  python3 -I "$TOOL" check-download --file "$dest.part" --size "$size"
  mv "$dest.part" "$dest"
  rm -f "$dest.headers"
  printf '%s' "$etag" > "$dest.ok"
  n_fetched=$((n_fetched + 1)); bytes=$((bytes + size))
done < "$SOURCES"

[ "$n_total" -eq 84 ] || { echo "sources.tsv has $n_total rows, expected 84" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n_total fetched_now=$n_fetched bytes=$bytes"
