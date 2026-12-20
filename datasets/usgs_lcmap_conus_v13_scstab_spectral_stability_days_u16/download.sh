#!/usr/bin/env bash
# Download the 18 pinned USGS LCMAP CONUS v1.3 SCSTAB (Spectral Stability
# Period, product year 2021) COGs listed in sources.tsv from the Microsoft
# Planetary Computer 'lcmap' container of the landcoverdata storage account.
#
# Access: the container needs a short-lived read-only SAS signature that the
# Planetary Computer issues anonymously (no account, key, or login) at
# /api/sas/v1/token/landcoverdata/lcmap. Only the unsigned hrefs are pinned;
# the signature is requested at run time, stored under a mode-700 directory,
# refreshed every 20 minutes (and after any failed transfer), and never printed.
#
# Only the 'scstab' asset of each 2021 item is fetched; the sibling SCLAST,
# SCTIME, SCMAG, SCMQA and land-cover layers never are.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="usgs_lcmap_conus_v13_scstab_spectral_stability_days_u16"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RASTER_DIR="$DOWNLOAD_DIR/rasters"
SAS_DIR="$DOWNLOAD_DIR/sas"
SOURCES="$RECIPE_DIR/sources.tsv"
mkdir -p "$LOG_DIR" "$RASTER_DIR" "$SAS_DIR"
chmod 700 "$SAS_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/landcoverdata/lcmap"
SAS_JSON="$SAS_DIR/landcoverdata_lcmap.json"
EXPECTED_FILES=18
EXPECTED_BYTES=573596643

# ---- validate the pinned plan before any network access -------------------
python3 - "$SOURCES" "$EXPECTED_FILES" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
path, n_expected, bytes_expected = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))
assert len(rows) == n_expected, f"plan rows {len(rows)} != {n_expected}"
assert sum(int(r["size_bytes"]) for r in rows) == bytes_expected, "plan byte total mismatch"
assert len({r["tile"] for r in rows}) == n_expected, "duplicate tiles in plan"
for r in rows:
    t = r["tile"]
    assert re.fullmatch(r"\d{6}", t), t
    assert r["item_id"] == f"LCMAP_CU_{t}_2021_V13_CCDC", r["item_id"]
    pat = (rf"https://landcoverdata\.blob\.core\.windows\.net/lcmap/CU/V13/{t}/2021/"
           rf"LCMAP_CU_{t}_2021_\d{{8}}_V13_CCDC/LCMAP_CU_{t}_2021_\d{{8}}_V13_SCSTAB\.tif")
    assert re.fullmatch(pat, r["url"]), f"unexpected URL for {t}: {r['url']}"
    assert re.fullmatch(r"[0-9a-f]{32}", r["content_md5_hex"]), t
print(f"plan_ok rows={len(rows)} bytes={bytes_expected}")
PY

sas_query=""
refresh_sas() {
  local age=999999
  if [ -s "$SAS_JSON" ]; then
    age=$(( $(date +%s) - $(stat -c %Y "$SAS_JSON") ))
  fi
  if [ "$age" -gt 1200 ] || [ -z "$sas_query" ]; then
    if [ "$age" -gt 1200 ]; then
      echo "request_sas_signature account=landcoverdata container=lcmap"
      curl --globoff -fsSL --retry 5 --retry-all-errors --retry-delay 3 \
        --connect-timeout 30 --max-time 60 -A "$UA" -o "$SAS_JSON.tmp" "$SAS_ENDPOINT"
      chmod 600 "$SAS_JSON.tmp"
      mv "$SAS_JSON.tmp" "$SAS_JSON"
    fi
    sas_query="$(python3 -c 'import json,sys; t=str(json.load(open(sys.argv[1])).get("token","")).lstrip("?"); print(t) if t else sys.exit("SAS response has no signature")' "$SAS_JSON")"
  fi
}

file_ok() {
  # file_ok PATH SIZE MD5HEX -> 0 when size, MD5 and TIFF magic match the pin
  local path="$1" size="$2" md5="$3"
  [ -f "$path" ] || return 1
  [ "$(stat -c %s "$path")" = "$size" ] || return 1
  [ "$(md5sum "$path" | cut -d ' ' -f1)" = "$md5" ] || return 1
  [ "$(od -An -tx1 -N4 "$path" | tr -d ' \n')" = "49492a00" ] || return 1
}

fetched=0
cached=0
while IFS=$'\t' read -r region tile item_id lon_c lat_c s_mode_v s_mode_share s_zero size_bytes md5_hex url; do
  [ "$region" != "region" ] || continue
  out="$RASTER_DIR/$(basename "$url")"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && file_ok "$out" "$size_bytes" "$md5_hex"; then
    cached=$((cached + 1))
    echo "cache_hit tile=$tile bytes=$size_bytes"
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
      echo "fetch tile=$tile region=$region bytes=$size_bytes resume_from=$part_size attempt=$attempt"
      if ! curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
        -sS -o "$part" "${url}?${sas_query}"; then
        echo "WARN: curl exited non-zero tile=$tile attempt=$attempt (partial kept; forcing a fresh SAS signature)" >&2
        rm -f "$SAS_JSON"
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
      echo "WARN: complete file failed MD5/TIFF check tile=$tile attempt=$attempt; discarding" >&2
      rm -f "$part"
    fi
  done
  if ! file_ok "$out" "$size_bytes" "$md5_hex"; then
    echo "FATAL: could not obtain a valid copy of tile=$tile (rerun resumes any partial)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "validated tile=$tile bytes=$size_bytes md5=$md5_hex"
done < "$SOURCES"
sas_query=""

# ---- semantic header validation of every pinned COG -----------------------
python3 "$RECIPE_DIR/scripts/lcmap_cog.py" --check-headers "$SOURCES" "$RASTER_DIR"

# ---- receipts (sha256) for build provenance --------------------------------
receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'tile\tsize_bytes\tmd5\tsha256\n' > "$receipts.tmp"
total=0
count=0
while IFS=$'\t' read -r region tile item_id lon_c lat_c s_mode_v s_mode_share s_zero size_bytes md5_hex url; do
  [ "$region" != "region" ] || continue
  out="$RASTER_DIR/$(basename "$url")"
  printf '%s\t%s\t%s\t%s\n' "$tile" "$size_bytes" "$md5_hex" "$(sha256sum "$out" | cut -d ' ' -f1)" >> "$receipts.tmp"
  total=$((total + size_bytes))
  count=$((count + 1))
done < "$SOURCES"
mv "$receipts.tmp" "$receipts"

present="$(find "$RASTER_DIR" -maxdepth 1 -type f -name 'LCMAP_CU_*_2021_*_V13_SCSTAB.tif' | wc -l | tr -d ' ')"
if [ "$count" -ne "$EXPECTED_FILES" ] || [ "$present" -ne "$EXPECTED_FILES" ] || [ "$total" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: expected $EXPECTED_FILES files / $EXPECTED_BYTES bytes; plan=$count present=$present bytes=$total" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count fetched=$fetched cached=$cached bytes=$total"
