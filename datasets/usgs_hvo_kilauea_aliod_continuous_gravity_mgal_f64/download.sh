#!/usr/bin/env bash
# Download the pinned HOVL station-year zips (2015, 2016, 2018) of the USGS HVO
# continuous gravity data release (doi:10.5066/P9PP5LX1) plus its data
# dictionary, validating ScienceBase item metadata, sizes, MD5s and ZIP
# structure.
#
# ScienceBase ignores HTTP Range (it answers 200 with the full body), so a
# partial .part file cannot be resumed: an interrupted transfer is restarted
# from byte 0. Transfers are bounded by stall detection, never by --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_hvo_kilauea_aliod_continuous_gravity_mgal_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
ITEM_ID="5f73e77082cef8d1839962c7"
ITEM_URL="https://www.sciencebase.gov/catalog/item/$ITEM_ID?format=json"
FILE_BASE="https://www.sciencebase.gov/catalog/file/get/$ITEM_ID?f=__disk__"
UA="openzl-public-datasets-usgs-hvo-gravity/1.0"

# name|disk path (URL-encoded)|size bytes|md5 (from ScienceBase item JSON, 2026-12-23)
RESOURCES=(
  "Data Dictionary for Kilauea continuous gravity data.docx|6c%2F92%2F59%2F6c9259619fd28d746ad33de43ee42aa0af5486aa|17798|94eb8a2274006b41d9ef6ff40841c92b"
  "HOVL_2015.zip|9c%2Fca%2F4b%2F9cca4b35f4cf507a7240abc516778381834cbf49|160826598|f00c8408830d5bdad0e11275257cd2fe"
  "HOVL_2016.zip|37%2F44%2F29%2F37442912827ebe8fb52e57f44e8ee77f103ee3b5|18794899|e655f6149b223a5572af46fbe3708ffc"
  "HOVL_2018.zip|90%2F33%2Fc8%2F9033c803f65a37ded2484fcdfeeab943665ed7d1|47533012|4ab97f4ceef1f2dc5db3131c548268e7"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. ScienceBase item metadata: identity, file list, sizes and MD5s.
item_json="$DOWNLOAD_DIR/item.json"
rm -f "$item_json.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 180 --max-filesize 5000000 \
  --user-agent "$UA" --header "Accept: application/json" \
  --output "$item_json.part" "$ITEM_URL"
mv "$item_json.part" "$item_json"

printf '%s\n' "${RESOURCES[@]}" > "$DOWNLOAD_DIR/pinned_resources.txt"
python3 -I - "$item_json" "$ITEM_ID" "$DOWNLOAD_DIR/pinned_resources.txt" <<'PY'
import json
import sys

item = json.load(open(sys.argv[1], encoding="utf-8"))
item_id = sys.argv[2]
if item.get("id") != item_id:
    raise SystemExit(f"unexpected ScienceBase item id {item.get('id')!r}")
title = str(item.get("title") or "")
if "Continuous gravity data from K" not in title or "Hawai" not in title:
    raise SystemExit(f"unexpected item title {title!r}")
dois = [i.get("key") for i in item.get("identifiers") or [] if isinstance(i, dict)]
if not any("10.5066/P9PP5LX1" in str(d) for d in dois):
    raise SystemExit(f"item does not carry DOI 10.5066/P9PP5LX1: {dois!r}")
files = {f.get("name"): f for f in item.get("files") or [] if isinstance(f, dict)}
for line in open(sys.argv[3], encoding="utf-8"):
    line = line.rstrip("\n")
    if not line:
        continue
    name, disk, size, md5 = line.split("|")
    entry = files.get(name)
    if entry is None:
        raise SystemExit(f"pinned file {name!r} missing from item")
    if int(entry.get("size") or -1) != int(size):
        raise SystemExit(f"{name}: size changed {entry.get('size')!r} != {size}")
    checksum = entry.get("checksum") or {}
    if str(checksum.get("type")).upper() != "MD5" or str(checksum.get("value")).lower() != md5:
        raise SystemExit(f"{name}: checksum changed {checksum!r}")
    if disk.replace("%2F", "/") not in str(entry.get("url", "")).replace("%2F", "/"):
        raise SystemExit(f"{name}: download URL changed {entry.get('url')!r}")
print(f"item_validation=ok item={item_id} title={title!r} files={len(files)}")
PY

fetch_whole() {
  # $1 url, $2 output path, $3 expected size, $4 expected md5
  local url="$1" out="$2" size="$3" md5="$4" attempt rc
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if [ "$(stat -c %s "$out")" = "$size" ] && printf '%s  %s\n' "$md5" "$out" | md5sum --check --status; then
      echo "cache_hit file=$(basename "$out") bytes=$size md5=$md5"
      return 0
    fi
    echo "cached file invalid, refetching: $(basename "$out")"
    rm -f "$out"
  fi
  for attempt in 1 2 3 4 5; do
    rm -f "$out.part"   # server ignores Range: never resume, restart from byte 0
    rc=0
    curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --max-filesize "$((size + 1024))" \
      --user-agent "$UA" --output "$out.part" "$url" || rc=$?
    if [ "$rc" = 0 ] && [ "$(stat -c %s "$out.part")" = "$size" ]; then
      if printf '%s  %s\n' "$md5" "$out.part" | md5sum --check --status; then
        mv "$out.part" "$out"
        echo "fetched file=$(basename "$out") bytes=$size md5=$md5 attempt=$attempt"
        return 0
      fi
      echo "MD5 mismatch for $(basename "$out") (attempt $attempt)" >&2
    else
      echo "transfer failed for $(basename "$out") rc=$rc bytes=$(stat -c %s "$out.part" 2>/dev/null || echo 0) (attempt $attempt)" >&2
    fi
    sleep 10
  done
  rm -f "$out.part"
  echo "FATAL: could not fetch $(basename "$out") after 5 attempts" >&2
  return 1
}

# 2. Data dictionary and station-year zips.
for entry in "${RESOURCES[@]}"; do
  IFS='|' read -r name disk size md5 <<< "$entry"
  local_name="$name"
  case "$name" in *.docx) local_name="data_dictionary.docx" ;; esac
  fetch_whole "$FILE_BASE$disk" "$DOWNLOAD_DIR/$local_name" "$size" "$md5"
done

# 3. Semantic validation: dictionary unit text and ZIP structure/CRCs.
python3 -I "$RECIPE_DIR/scripts/validate_downloads.py" "$DOWNLOAD_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
