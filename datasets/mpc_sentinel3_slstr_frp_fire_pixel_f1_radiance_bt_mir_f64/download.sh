#!/usr/bin/env bash
# Download the pinned Sentinel-3A/3B SLSTR SL_2_FRP (NTC, product baseline 004,
# processor IPF-SL-2-FRP 01.09 / FRP_NTC.004.08.02) granules listed in
# granules.tsv from the Microsoft Planetary Computer collection
# sentinel-3-slstr-frp-l2-netcdf (Copernicus Sentinel data).
#
# Source-side projection: of each granule's FRP_in.nc (0.55-1.3 MB, dominated
# by the 1200x1500 'flags' raster) only two byte ranges are fetched:
#   1. the first 64 KiB (HDF5 superblock, root group, heaps, object headers
#      and the chunk B-tree leaves of every per-fire variable);
#   2. the byte span holding the single Day_night chunk and the single
#      F1_Fire_pixel_radiance chunk, located from (1) by scripts/frp.py span.
# Network I/O is curl only.  Python parses the anonymous Planetary Computer SAS
# response, locates the chunk span, and validates every granule:
# scripts/frp.py validate assembles both parts at their offsets in an image of
# the pinned file size and checks HDF5 end-of-file = STAC file:size, lookup3
# checksums of every metadata block it walks, processing_baseline, processor,
# title, product_name, institution PS1/PS2, F1 IEEE binary64 LE with
# shuffle(8)+deflate in one chunk (zlib Adler-32 + exact inflated length),
# no fill/packing attributes, fire count = pinned count >= 1,000, every value
# finite and > 0, Day_night 0/1.  The whole-file STAC MD5 cannot be checked
# on a partial fetch; it is kept in the index for provenance only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
PARTS_DIR="$DOWNLOAD_DIR/parts"
mkdir -p "$LOG_DIR" "$PARTS_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/download.$RUN_TS.log"
LATEST_LOG="$LOG_DIR/download.latest.log"
exec > >(tee "$LOG_FILE" "$LATEST_LOG") 2>&1

echo "[$(date -Is)] download start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

UA="${PC_UA:-openzl-public-datasets/1.0}"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
VALIDATOR="$RECIPE_DIR/scripts/frp.py"
PLAN="$RECIPE_DIR/granules.tsv"
# Pinned by discover.sh (see README.md); update all three together when re-pinning.
PLAN_SHA256="911a42f224280ea7a95849b88d22dda83ec85909b201fae6d47ed442d8d50eae"
EXPECTED_FILES=495
EXPECTED_SOURCE_FILE_BYTES=493779695
SAS_MAX_AGE_S=2400
HEAD_BYTES=65536

actual_sha="$(sha256sum "$PLAN" | cut -d' ' -f1)"
if [ "$actual_sha" != "$PLAN_SHA256" ]; then
  echo "FATAL: granules.tsv sha256 $actual_sha != pinned $PLAN_SHA256" >&2
  exit 1
fi
python3 - "$PLAN" "$EXPECTED_FILES" "$EXPECTED_SOURCE_FILE_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: plan has {len(rows)} rows, expected {sys.argv[2]}")
if len({r["item_id"] for r in rows}) != len(rows) or len({r["url"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate item or url in plan")
for r in rows:
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) or not re.fullmatch(
            r"https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/SLSTR/SL_2_FRP___/\d{4}/\d{2}/\d{2}/"
            r"S3[AB]_SL_2_FRP____[0-9T_]+_[0-9A-Z_]+_PS[12]_O_NT_004\.SEN3/FRP_in\.nc", r["url"]) \
            or r["processing_baseline"] != "FRP_NTC.004.08.02" or int(r["n_fires"]) < 1000:
        raise SystemExit(f"FATAL: malformed plan row {r['item_id']}")
total = sum(int(r["size_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"FATAL: plan source-file bytes {total} != {sys.argv[3]}")
print(f"plan ok rows={len(rows)} source_file_bytes={total} (only a 64 KiB header and one chunk span per file are fetched)")
PY

fsize() {
  if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi
}

# valid_parts <stem> <product_name> <eof> <n_fires>
valid_parts() {
  local stem="$1"
  [ -s "$stem.head" ] && [ -s "$stem.span" ] && [ -s "$stem.span.json" ] || return 1
  python3 "$VALIDATOR" validate "$stem" "$2" "$3" "$4" > "$stem.validation.json"
}

SAS_QS=""
SAS_TIME=0
get_sas() {
  # Anonymous, short-lived read SAS for the public sentinel-3 container; no
  # account, key, or login is involved. Never logged.
  local response
  response="$(curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 3 \
    --connect-timeout 30 --max-time 60 -A "$UA" "$SAS_ENDPOINT")"
  SAS_QS="$(printf '%s' "$response" | python3 -c '
import json, sys
doc = json.load(sys.stdin)
value = str(doc.get("token", "")).lstrip("?")
if not value or "sig=" not in value:
    raise SystemExit("Planetary Computer SAS response has no signature")
print(value)
')"
  SAS_TIME="$(date +%s)"
  echo "sas_ok container=sentinel3euwest/sentinel-3 expiry=$(printf '%s' "$response" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("msft:expiry",""))')"
}

# fetch_range <url> <first> <last> <out>: byte range into <out>.part, exact length, then rename.
fetch_range() {
  local url="$1" first="$2" last="$3" out="$4" want attempt=1
  want=$((last - first + 1))
  rm -f "$out.part"
  until curl --globoff -fsSL --retry 10 --retry-all-errors --retry-delay 5 \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
      -r "$first-$last" -o "$out.part" "${url}?${SAS_QS}" < /dev/null \
      && [ "$(fsize "$out.part")" = "$want" ]; do
    if [ "$attempt" -ge 4 ]; then
      echo "FATAL: range $first-$last failed repeatedly for $url (got $(fsize "$out.part") of $want bytes)" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    echo "retrying range $first-$last with a fresh SAS (attempt $attempt)"
    rm -f "$out.part"
    get_sas
    sleep 5
  done
  mv "$out.part" "$out"
}

downloaded=0
fetched_bytes=0
while IFS=$'\t' read -r slot item start orbit rorb aorb clon clat url size md5 nfires baseline processor; do
  [ "$item" != "item_id" ] || continue
  stem="$PARTS_DIR/$item"
  sen3="${url%/*}"
  product="${sen3##*/}"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_parts "$stem" "$product" "$size" "$nfires" 2>/dev/null; then
    downloaded=$((downloaded + 1))
    continue
  fi
  rm -f "$stem.head" "$stem.span" "$stem.span.json" "$stem.validation.json"
  if [ -z "$SAS_QS" ] || [ $(( $(date +%s) - SAS_TIME )) -gt "$SAS_MAX_AGE_S" ]; then
    get_sas
  fi
  head_last=$(( (size < HEAD_BYTES ? size : HEAD_BYTES) - 1 ))
  fetch_range "$url" 0 "$head_last" "$stem.head"
  if ! span_line="$(python3 "$VALIDATOR" span "$stem.head" "$size" "$nfires")"; then
    echo "FATAL: header of item=$item does not locate the F1/Day_night chunks" >&2
    rm -f "$stem.head"
    exit 1
  fi
  read -r span_first span_last <<< "$span_line"
  if ! [[ "$span_first" =~ ^[0-9]+$ && "$span_last" =~ ^[0-9]+$ ]] || [ "$span_last" -lt "$span_first" ]; then
    echo "FATAL: bad chunk span '$span_line' for item=$item" >&2
    exit 1
  fi
  fetch_range "$url" "$span_first" "$span_last" "$stem.span"
  printf '{"eof": %d, "span_end": %d, "span_start": %d}\n' "$size" "$((span_last + 1))" "$span_first" > "$stem.span.json"
  if ! valid_parts "$stem" "$product" "$size" "$nfires"; then
    echo "FATAL: fetched parts failed validation item=$item" >&2
    rm -f "$stem.head" "$stem.span" "$stem.span.json" "$stem.validation.json"
    exit 1
  fi
  got=$(( head_last + 1 + span_last - span_first + 1 ))
  downloaded=$((downloaded + 1))
  fetched_bytes=$((fetched_bytes + got))
  echo "validated $downloaded/$EXPECTED_FILES slot=$slot item=$item fetched=$got $(cat "$stem.validation.json")"
done < "$PLAN"
SAS_QS=""

found="$(find "$PARTS_DIR" -maxdepth 1 -type f -name 'S3?_SL_2_FRP_*.validation.json' | wc -l | tr -d ' ')"
if [ "$downloaded" -ne "$EXPECTED_FILES" ] || [ "$found" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES validated granules, downloaded=$downloaded found=$found" >&2
  exit 1
fi
total="$(du -sb "$PARTS_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID granules=$found parts_dir_bytes=$total fetched_this_run=$fetched_bytes"
