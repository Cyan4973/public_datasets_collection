#!/usr/bin/env bash
# Download the 148 pinned MOD10A2.061 Terra Eight_Day_Snow_Cover COGs listed
# in sources.tsv from the Microsoft Planetary Computer MODIS 6.1 COG container.
#
# Access: the container needs a short-lived read-only SAS signature. The
# Planetary Computer issues it anonymously (no account, key, or login) at
# /api/sas/v1/token/modiseuwest/modis-061-cogs. The signature is held only
# in a shell variable: it is never written to disk or printed. It is
# refreshed every 20 minutes and after any failed transfer. That endpoint
# sometimes answers with non-JSON when hit quickly, so the request retries
# with exponential backoff.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="mpc_modis_mod10a2_eight_day_snow_chronology_u8"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RASTER_DIR="$DOWNLOAD_DIR/rasters"
SOURCES="$RECIPE_DIR/sources.tsv"
mkdir -p "$LOG_DIR" "$RASTER_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/modiseuwest/modis-061-cogs"
EXPECTED_FILES=148
EXPECTED_BYTES=304032389
LAYER="Eight_Day_Snow_Cover"

# ---- validate the pinned plan before any network access -------------------
python3 - "$SOURCES" "$EXPECTED_FILES" "$EXPECTED_BYTES" <<'PY'
import csv, datetime as dt, re, sys
path, n_expected, bytes_expected = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))
assert len(rows) == n_expected, f"plan rows {len(rows)} != {n_expected}"
assert sum(int(r["size_bytes"]) for r in rows) == bytes_expected, "plan byte total mismatch"
assert len({r["item_id"] for r in rows}) == n_expected, "duplicate item IDs in plan"
assert len({(r["period_start"], r["tile"]) for r in rows}) == n_expected, "duplicate tile/period in plan"
periods = {"2023-11-01", "2023-12-03", "2024-01-01", "2024-02-02", "2024-03-05", "2024-04-06"}
for r in rows:
    item, tile, start, end = r["item_id"], r["tile"], r["period_start"], r["period_end"]
    assert start in periods, f"period outside the declared season grid: {start}"
    d0 = dt.date.fromisoformat(start)
    assert dt.date.fromisoformat(end) == d0 + dt.timedelta(days=7), f"period is not 8 days: {item}"
    doy = d0.timetuple().tm_yday
    assert r["doy"] == f"{doy:03d}", item
    assert re.fullmatch(r"h\d\dv0[2-4]", tile), tile
    assert float(r["ov_zero_fraction"]) <= 0.40, item
    assert re.fullmatch(rf"MOD10A2\.A{start[:4]}{doy:03d}\.{tile}\.061\.\d{{13}}", item), item
    h, v = tile[1:3], tile[4:6]
    want = (f"https://modiseuwest.blob.core.windows.net/modis-061-cogs/MOD10A2/{h}/{v}/"
            f"{start[:4]}{doy:03d}/{item}_Eight_Day_Snow_Cover.tif")
    assert r["url"] == want, f"unexpected URL for {item}"
    assert re.fullmatch(r"[0-9a-f]{32}", r["content_md5_hex"]), item
    assert 0 < int(r["size_bytes"]) < 20_000_000, item
print(f"plan_ok rows={len(rows)} tiles={len({r['tile'] for r in rows})} bytes={bytes_expected}")
PY

sas_query=""
sas_at=0
fetch_sas() {
  # Request a fresh anonymous signature into memory; retry on transport errors
  # and on non-JSON or token-less answers, with exponential backoff.
  local attempt body token
  for attempt in 1 2 3 4 5 6 7 8; do
    echo "request_sas_signature account=modiseuwest container=modis-061-cogs attempt=$attempt"
    body="$(curl --globoff -fsSL --retry 3 --retry-all-errors --retry-delay 3 \
        --connect-timeout 30 --max-time 60 -A "$UA" "$SAS_ENDPOINT" 2>/dev/null || true)"
    token="$(printf '%s' "$body" | python3 -c 'import json,sys
try:
    t = str(json.load(sys.stdin).get("token", "")).lstrip("?")
except Exception:
    t = ""
print(t if len(t) > 20 else "")' 2>/dev/null || true)"
    if [ -n "$token" ]; then
      sas_query="$token"
      sas_at="$(date +%s)"
      return 0
    fi
    echo "WARN: SAS endpoint gave no usable JSON token (attempt $attempt); backing off" >&2
    sleep $((5 * 2 ** (attempt - 1) > 300 ? 300 : 5 * 2 ** (attempt - 1)))
  done
  echo "FATAL: could not obtain an anonymous SAS signature from $SAS_ENDPOINT" >&2
  exit 1
}

refresh_sas() {
  if [ -z "$sas_query" ] || [ $(( $(date +%s) - sas_at )) -gt 1200 ]; then
    fetch_sas
  fi
}

file_ok() {
  # file_ok PATH SIZE MD5HEX -> 0 when size, MD5, and TIFF magic all match
  local path="$1" size="$2" md5="$3"
  [ -f "$path" ] || return 1
  [ "$(stat -c %s "$path")" = "$size" ] || return 1
  [ "$(md5sum "$path" | cut -d ' ' -f1)" = "$md5" ] || return 1
  [ "$(od -An -tx1 -N4 "$path" | tr -d ' \n')" = "49492a00" ] || return 1
}

fetched=0
cached=0
while IFS=$'\t' read -r period_start period_end doy tile center_lat center_lon item_id production_datetime size_bytes md5_hex ov_zero hdr_snow hdr_cloud url; do
  [ "$period_start" != "period_start" ] || continue
  out="$RASTER_DIR/${item_id}_${LAYER}.tif"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && file_ok "$out" "$size_bytes" "$md5_hex"; then
    cached=$((cached + 1))
    echo "cache_hit item=$item_id bytes=$size_bytes"
    continue
  fi
  rm -f "$out"
  part="$out.part"
  for attempt in 1 2 3 4; do
    part_size=0
    [ -f "$part" ] && part_size="$(stat -c %s "$part")"
    if [ "$part_size" -gt "$size_bytes" ]; then
      rm -f "$part"
      part_size=0
    fi
    if [ "$part_size" -lt "$size_bytes" ]; then
      refresh_sas
      echo "fetch item=$item_id tile=$tile period=$period_start bytes=$size_bytes resume_from=$part_size attempt=$attempt"
      if ! curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
        -sS -o "$part" "${url}?${sas_query}" 2> >(sed -E 's/\?[^ ]*sig=[^ ]*/?<sas>/g' >&2); then
        echo "WARN: curl exited non-zero item=$item_id attempt=$attempt (partial kept; forcing a fresh SAS signature)" >&2
        sas_query=""
        sleep $((attempt * 15))
      fi
      part_size=0
      [ -f "$part" ] && part_size="$(stat -c %s "$part")"
    fi
    if [ "$part_size" -eq "$size_bytes" ]; then
      if file_ok "$part" "$size_bytes" "$md5_hex"; then
        mv "$part" "$out"
        break
      fi
      echo "WARN: complete file failed MD5/TIFF check item=$item_id attempt=$attempt; discarding" >&2
      rm -f "$part"
    fi
  done
  if ! file_ok "$out" "$size_bytes" "$md5_hex"; then
    echo "FATAL: could not obtain a valid copy of item=$item_id (rerun resumes any partial)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "validated item=$item_id bytes=$size_bytes md5=$md5_hex"
done < "$SOURCES"
sas_query=""

# ---- semantic header validation of every pinned COG -----------------------
python3 "$RECIPE_DIR/scripts/mod10a2_cog.py" --check-headers "$SOURCES" "$RASTER_DIR"

# ---- receipts (sha256) for build provenance --------------------------------
receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'item_id\tsize_bytes\tmd5\tsha256\n' > "$receipts.tmp"
total=0
count=0
while IFS=$'\t' read -r period_start period_end doy tile center_lat center_lon item_id production_datetime size_bytes md5_hex ov_zero hdr_snow hdr_cloud url; do
  [ "$period_start" != "period_start" ] || continue
  out="$RASTER_DIR/${item_id}_${LAYER}.tif"
  printf '%s\t%s\t%s\t%s\n' "$item_id" "$size_bytes" "$md5_hex" "$(sha256sum "$out" | cut -d ' ' -f1)" >> "$receipts.tmp"
  total=$((total + size_bytes))
  count=$((count + 1))
done < "$SOURCES"
mv "$receipts.tmp" "$receipts"

present="$(find "$RASTER_DIR" -maxdepth 1 -type f -name "MOD10A2.*_${LAYER}.tif" | wc -l | tr -d ' ')"
if [ "$count" -ne "$EXPECTED_FILES" ] || [ "$present" -ne "$EXPECTED_FILES" ] || [ "$total" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes; plan=$count present=$present bytes=$total" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count fetched=$fetched cached=$cached bytes=$total"
