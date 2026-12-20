#!/usr/bin/env bash
# Download the pinned Middlebury 2005/2006 FullSize ground-truth disparity maps
# (disp1.png, disp5.png) and their auxiliary dmin.txt for every scene that has
# public ground truth (6 + 21 scenes; 54 PNGs + 27 dmin.txt, 4,965,860 bytes),
# plus the license/permission page. Every file is checked against its pinned
# size and sha256 and semantically validated (PNG IHDR 8-bit gray non-interlaced,
# full decode, plausible disparity statistics) before it is kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="middlebury_stereo_2005_2006_fullsize_gt_disparity_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
TOOL="$RECIPE_DIR/scripts/middlebury_disp.py"
LICENSE_URL="https://vision.middlebury.edu/stereo/data/"
UA="openzl-public-datasets-middlebury-disparity/1.0"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$TOOL" selftest

fetch() {  # url dest
  curl --fail --silent --show-error --location \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-time 600 \
    --user-agent "$UA" --output "$2" "$1"
}

# 1. License / permission page (small); confirm the grant is still published.
lic="$DL/stereo_data_index.html"
fetch "$LICENSE_URL" "$lic.part"
python3 -I -B - "$lic.part" <<'PY'
import re, sys
text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", open(sys.argv[1], encoding="latin-1").read()))
need = "We grant permission to use and publish all images and disparity maps on this website."
if need not in text:
    raise SystemExit("license page no longer carries the permission sentence")
print("license_ok permission sentence present")
PY
mv "$lic.part" "$lic"

# 2. Pinned data files.
n_ok=0
n_cached=0
while IFS=$'\t' read -r set scene file size sha url; do
  [ "$set" = "set" ] && continue
  dest="$DL/scenes$set/FullSize/$scene/$file"
  mkdir -p "$(dirname "$dest")"
  kind=png
  [ "$file" = "dmin.txt" ] && kind=dmin
  if [ -s "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && printf '%s  %s\n' "$sha" "$dest" | sha256sum --check --status; then
    n_cached=$((n_cached + 1))
  else
    rm -f "$dest" "$dest.part"
    fetch "$url" "$dest.part"
    actual_size="$(wc -c < "$dest.part" | tr -d ' ')"
    if [ "$actual_size" != "$size" ]; then
      echo "FATAL: size mismatch $url expected=$size actual=$actual_size" >&2
      exit 1
    fi
    if ! printf '%s  %s\n' "$sha" "$dest.part" | sha256sum --check --status; then
      echo "FATAL: sha256 mismatch $url" >&2
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  python3 -I -B "$TOOL" validate-file "$dest" "$kind"
  n_ok=$((n_ok + 1))
done < "$RESOURCES"

if [ "$n_ok" != 81 ]; then
  echo "FATAL: expected 81 validated files (54 PNG + 27 dmin.txt), got $n_ok" >&2
  exit 1
fi
echo "files_ok=$n_ok cached=$n_cached bytes=$(du -sb "$DL" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
