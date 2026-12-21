#!/usr/bin/env bash
# Download the 12 pinned PS1 rings.v3 r-band warp-mask FITS files listed in sources.tsv.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="ps1_gpc1_ipp_warp_mask_bitfield_u16"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ps1-warp-mask/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dest=$DOWNLOAD_DIR"

# Validate size, sha256, and FITS structure (SIMPLE, BINTABLE, GZIP_1 tile table, mask bit table).
validate() {
  python3 -I - "$RECIPE_DIR/scripts" "$1" "$2" "$3" <<'PY'
import hashlib, sys
sys.path.insert(0, sys.argv[1])
import ps1mask
path, size, sha = sys.argv[2], int(sys.argv[3]), sys.argv[4]
buf = open(path, "rb").read()
if len(buf) != size:
    raise SystemExit(f"size {len(buf)} != pinned {size}")
if buf[:30] != b"SIMPLE  =                    T":
    raise SystemExit("payload is not FITS (no SIMPLE = T card)")
digest = hashlib.sha256(buf).hexdigest()
if digest != sha:
    raise SystemExit(f"sha256 {digest} != pinned {sha}")
info = ps1mask.parse_file(buf)
print(f"valid {path.rsplit('/', 1)[1]} {info['width']}x{info['height']} tiles={len(info['descriptors'])}")
PY
}

total=0
count=0
while IFS=$'\t' read -r label ra dec projcell subcell url size sha rest; do
  [ "$label" = "label" ] && continue
  name="${url##*/}"
  dest="$DOWNLOAD_DIR/$name"
  if [ -s "$dest" ] && validate "$dest" "$size" "$sha"; then
    echo "cache_hit $name"
  else
    rm -f "$dest"
    part="$dest.part"
    if [ -s "$part" ] && [ "$(wc -c < "$part")" -gt "$size" ]; then rm -f "$part"; fi
    echo "fetch $label $url"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$part" "$url"
    if ! validate "$part" "$size" "$sha"; then
      echo "FATAL: invalid payload for $name; removing partial file" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$dest"
  fi
  total=$((total + size))
  count=$((count + 1))
done < "$RECIPE_DIR/sources.tsv"

if [ "$count" -ne 12 ]; then
  echo "FATAL: expected 12 sources, processed $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
