#!/usr/bin/env bash
# Download the nine pinned GAP/LANDFIRE NTE 2011 v3.0 state-subset zips from
# ScienceBase (item 592f007de4b0e9bd0ea793c2) and validate them.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_gap_landfire_nte2011_state_ecosystem_class_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
STATES="$RECIPE_DIR/states.tsv"
TOOL="$RECIPE_DIR/scripts/gaplf_tiff.py"
ITEM_URL="https://www.sciencebase.gov/catalog/item/592f007de4b0e9bd0ea793c2?format=json"
UA="openzl-public-datasets/1.0 (numeric dataset collection)"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Item metadata: confirm the pinned file list (name, size, MD5, URL) is live.
item="$DOWNLOAD_DIR/item_592f007de4b0e9bd0ea793c2.json"
rm -f "$item.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 180 --max-filesize 20000000 -A "$UA" -H "Accept: application/json" \
  -o "$item.part" "$ITEM_URL"
mv "$item.part" "$item"
python3 -I - "$item" "$STATES" <<'PY'
import json, sys
item = json.load(open(sys.argv[1], encoding="utf-8"))
if item.get("id") != "592f007de4b0e9bd0ea793c2":
    raise SystemExit(f"unexpected item id {item.get('id')!r}")
if "GAP/LANDFIRE National Terrestrial Ecosystems 2011" not in (item.get("title") or ""):
    raise SystemExit(f"unexpected item title {item.get('title')!r}")
files = {f.get("name"): f for f in item.get("files") or []}
n = 0
for line in open(sys.argv[2], encoding="utf-8"):
    if line.startswith("#") or line.startswith("state\t") or not line.strip():
        continue
    st, name, size, md5, w, h, dec, url = line.rstrip("\n").split("\t")
    f = files.get(name)
    if f is None:
        raise SystemExit(f"{name} no longer listed in the ScienceBase item")
    if int(f.get("size") or -1) != int(size):
        raise SystemExit(f"{name}: size changed {f.get('size')} != {size}")
    ck = f.get("checksum") or {}
    if str(ck.get("type", "")).upper() != "MD5" or ck.get("value") != md5:
        raise SystemExit(f"{name}: checksum changed {ck}")
    if f.get("url") != url:
        raise SystemExit(f"{name}: download URL changed {f.get('url')}")
    n += 1
if n != 9:
    raise SystemExit(f"expected 9 pinned states, found {n}")
print(f"item_validation=ok files_listed={len(files)} pinned={n}")
PY

# 2. State zips. ScienceBase ignores Range requests, so each zip is fetched
#    whole into a .part file (stall-bounded, retried) and renamed after the
#    size / MD5 / TIFF-header checks pass.
validate_zip() {  # path state size md5 width height
  local path="$1" st="$2" size="$3" md5="$4" w="$5" h="$6"
  local actual
  actual="$(stat -c %s "$path")"
  if [ "$actual" != "$size" ]; then
    echo "size mismatch $path: $actual != $size"; return 1
  fi
  if ! printf '%s  %s\n' "$md5" "$path" | md5sum --check --status; then
    echo "md5 mismatch $path"; return 1
  fi
  python3 -I "$TOOL" header --zip "$path" --state "$st" --width "$w" --height "$h"
}

grep -v -e '^#' -e '^state	' "$STATES" | while IFS=$'\t' read -r st name size md5 w h _dec url; do
  [ -n "$st" ] || continue
  out="$DOWNLOAD_DIR/$name"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && validate_zip "$out" "$st" "$size" "$md5" "$w" "$h"; then
    echo "cache_hit state=$st path=$out"
    continue
  fi
  rm -f "$out" "$out.part"
  ok=0
  for attempt in 1 2 3; do
    echo "fetch state=$st attempt=$attempt bytes=$size url=$url"
    if curl --fail --location --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
         --speed-limit 1024 --speed-time 120 --max-filesize "$((size + 1024))" \
         -A "$UA" -o "$out.part" "$url" \
       && validate_zip "$out.part" "$st" "$size" "$md5" "$w" "$h"; then
      mv "$out.part" "$out"
      ok=1
      break
    fi
    rm -f "$out.part"
    sleep 10
  done
  if [ "$ok" != 1 ]; then
    echo "FATAL: could not fetch a valid $name" >&2
    exit 1
  fi
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
