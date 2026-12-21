#!/usr/bin/env bash
# Download the 240 pinned Sentinel-3A/3B SRAL SR_2_LAN (Level-2 land, NT,
# processing baseline 004) standard_measurement.nc files listed in
# sources.tsv from the Microsoft Planetary Computer collection
# sentinel-3-sral-lan-l2-netcdf (Copernicus Sentinel data, free and open).
#
# Network I/O is curl only. Python only parses the anonymous Planetary
# Computer SAS response and validates the downloaded files: exact size,
# MD5 (= STAC file:checksum = Azure Content-MD5, checked by discover.sh), and
# the HDF5/NetCDF structure and packing attributes of elevation_ocog_20_ku via
# scripts/s3lan.py validate (int32, scale_factor 1e-4, add_offset 0,
# _FillValue 2147483647, baseline 004, product_name = .SEN3 directory).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_sral_lan_ocog_20hz_surface_elevation_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
NC_DIR="$DOWNLOAD_DIR/nc"
mkdir -p "$LOG_DIR" "$NC_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$LOG_DIR/download.$RUN_TS.log"
LATEST_LOG="$LOG_DIR/download.latest.log"
exec > >(tee "$LOG_FILE" "$LATEST_LOG") 2>&1

echo "[$(date -Is)] download start dataset=$DATASET_ID"
export PYTHONDONTWRITEBYTECODE=1

UA="${PC_UA:-openzl-public-datasets/1.0}"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
VALIDATOR="$RECIPE_DIR/scripts/s3lan.py"
PLAN="$RECIPE_DIR/sources.tsv"
EXPECTED_FILES=240
EXPECTED_TOTAL_BYTES=2740687285
SAS_MAX_AGE_S=1800   # SAS tokens last about an hour; refresh every 30 minutes

python3 - "$PLAN" "$EXPECTED_FILES" "$EXPECTED_TOTAL_BYTES" <<'PY'
import csv, re, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8"), delimiter="\t"))
if len(rows) != int(sys.argv[2]):
    raise SystemExit(f"FATAL: plan has {len(rows)} rows, expected {sys.argv[2]}")
if len({r["item_id"] for r in rows}) != len(rows) or len({r["url"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate item or url in plan")
if len({(r["platform"], r["cycle"], r["relative_orbit"], r["orbit_state"]) for r in rows}) != len(rows):
    raise SystemExit("FATAL: plan holds the same half-orbit twice")
pat = re.compile(r"^https://sentinel3euwest\.blob\.core\.windows\.net/sentinel-3/SRAL/SR_2_LAN___/\d{4}/\d{2}/\d{2}/"
                 r"S3[AB]_SR_2_LAN____\w+_O_NT_004\.SEN3/standard_measurement\.nc$")
for r in rows:
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_hex"]) or not pat.match(r["url"]) or r["baseline"] != "004":
        raise SystemExit(f"FATAL: malformed plan row {r['item_id']}")
total = sum(int(r["size_bytes"]) for r in rows)
if total != int(sys.argv[3]):
    raise SystemExit(f"FATAL: plan bytes {total} != {sys.argv[3]}")
print(f"plan ok rows={len(rows)} bytes={total}")
PY

fsize() {
  if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi
}

# valid_nc <file> <size> <md5_hex> <sen3_name>
valid_nc() {
  local path="$1" size="$2" md5="$3" sen3="$4" actual
  actual="$(fsize "$path")"
  if [ "$actual" != "$size" ]; then
    echo "size mismatch path=$path bytes=$actual expected=$size" >&2
    return 1
  fi
  actual="$(md5sum "$path" | cut -d' ' -f1)"
  if [ "$actual" != "$md5" ]; then
    echo "md5 mismatch path=$path md5=$actual expected=$md5" >&2
    return 1
  fi
  python3 "$VALIDATOR" validate "$path" "$sen3" > "$path.validation.json"
}

SAS_QS=""
SAS_AT=0
get_sas() {
  # Anonymous, short-lived read SAS for the public sentinel-3 container; no
  # account, key, or login is involved.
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
  SAS_AT=$SECONDS
  echo "sas_ok container=sentinel3euwest/sentinel-3 expiry=$(printf '%s' "$response" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("msft:expiry",""))')"
}

downloaded=0
while IFS=$'\t' read -r item platform start end state aorb cyc rorb bl ice ocean url size md5; do
  [ "$item" != "item_id" ] || continue
  out="$NC_DIR/$item.nc"
  sen3="${url%/*}"
  sen3="${sen3##*/}"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_nc "$out" "$size" "$md5" "$sen3"; then
    echo "cache_hit item=$item bytes=$size"
    downloaded=$((downloaded + 1))
    continue
  fi
  rm -f "$out" "$out.validation.json"
  if [ -z "$SAS_QS" ] || [ $((SECONDS - SAS_AT)) -ge "$SAS_MAX_AGE_S" ]; then
    get_sas
  fi
  part="$out.part"
  if [ "$(fsize "$part")" -gt "$size" ]; then
    echo "discarding oversized partial file $part"
    rm -f "$part"
  fi
  echo "fetch n=$((downloaded + 1)) item=$item platform=$platform start=$start bytes=$size resume_from=$(fsize "$part")"
  attempt=1
  until [ "$(fsize "$part")" = "$size" ] || \
      curl --globoff -fsSL -C - --retry 10 --retry-all-errors --retry-delay 5 \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
      -o "$part" "${url}?${SAS_QS}"; do
    if [ "$attempt" -ge 4 ]; then
      echo "FATAL: curl failed repeatedly for item=$item" >&2
      exit 1
    fi
    attempt=$((attempt + 1))
    echo "retrying item=$item with a fresh SAS (attempt $attempt)"
    get_sas
    sleep 5
  done
  if ! valid_nc "$part" "$size" "$md5" "$sen3"; then
    echo "FATAL: downloaded payload failed validation item=$item" >&2
    rm -f "$part" "$part.validation.json"
    exit 1
  fi
  mv "$part.validation.json" "$out.validation.json"
  mv "$part" "$out"
  echo "validated item=$item bytes=$size md5=$md5 $(cat "$out.validation.json")"
  downloaded=$((downloaded + 1))
done < "$PLAN"
SAS_QS=""

found="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3?_SR_2_LAN_*.nc' | wc -l | tr -d ' ')"
if [ "$downloaded" -ne "$EXPECTED_FILES" ] || [ "$found" -ne "$EXPECTED_FILES" ]; then
  echo "FATAL: expected $EXPECTED_FILES validated files, downloaded=$downloaded found=$found" >&2
  exit 1
fi
total="$(find "$NC_DIR" -maxdepth 1 -type f -name 'S3?_SR_2_LAN_*.nc' -printf '%s\n' | awk '{s+=$1} END {print s}')"
if [ "$total" -ne "$EXPECTED_TOTAL_BYTES" ]; then
  echo "FATAL: downloaded bytes $total != $EXPECTED_TOTAL_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$found bytes=$total"
