#!/usr/bin/env bash
# Download the 8 pinned Landsat 8/9 OLI-TIRS Collection 2 Level-2 Science
# Product (L2SP, Tier 1) ST_CDIST cloud-distance COGs listed in
# $RECIPE_DIR/sources.tsv from the Microsoft Planetary Computer landsat-c2-l2
# collection (asset `cdist`). No other band of the scenes is fetched.
#
# The plan (region, item id, product id, href, Content-Length, Azure
# Content-MD5, IFD-0 shape, overview statistics) was resolved on 2026-12-21
# by discover.sh (metadata-only STAC search + HEAD + header/overview range
# probes) and pinned in sources.tsv. Hrefs embed the USGS processing date and
# are pinned verbatim.
#
# Rights evidence is captured first (blocking): the Planetary Computer
# collection JSON (required, provenance; it carries NO rel=license link and a
# STAC license value of 'proprietary') plus at least one USGS grant document
# (the USGS data policy page, or the USGS-managed AWS Open Data Registry
# "USGS Landsat" entry), phrase-checked by scripts/rights_check.py and
# recorded with sha256 in rights_receipts.tsv.
#
# Access: the landsateuwest/landsat-c2 container needs a short-lived read-only
# SAS that the Planetary Computer issues anonymously (no account, key or
# login) at /api/sas/v1/token/landsateuwest/landsat-c2. It is fetched per run,
# held in a shell variable, refreshed every 15 minutes or after a failed
# transfer, and never logged. Network I/O is curl only; Python only validates.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RASTER_DIR="$DOWNLOAD_DIR/scenes"
mkdir -p "$LOG_DIR" "$RASTER_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/landsateuwest/landsat-c2"
PINNED="$RECIPE_DIR/sources.tsv"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
COG="$RECIPE_DIR/scripts/cdist_cog.py"
HELPER="$RECIPE_DIR/scripts/stac_select.py"
EXPECTED_SCENES=8
EXPECTED_BYTES=149265025
export PYTHONDONTWRITEBYTECODE=1

# The TIFF parsers are self-tested on synthetic tiled int16 TIFFs first.
python3 "$COG" selftest

if [ ! -f "$PINNED" ]; then
  echo "FATAL: missing pinned plan $PINNED (discover.sh documents how it was resolved)" >&2
  exit 1
fi
cp "$PINNED" "$PLAN.tmp"
python3 "$RECIPE_DIR/scripts/plan_check.py" "$PLAN.tmp" "$EXPECTED_SCENES" "$EXPECTED_BYTES"
mv "$PLAN.tmp" "$PLAN"

# ---- rights evidence (blocking; runs before any raster transfer) -----------
RIGHTS_DIR="$DOWNLOAD_DIR/rights"
RIGHTS_CHECK="$RECIPE_DIR/scripts/rights_check.py"
RIGHTS_RECEIPTS="$DOWNLOAD_DIR/rights_receipts.tsv"
MPC_COLLECTION_URL="https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2"
USGS_POLICY_URLS=(
  "https://www.usgs.gov/emergency-operations-portal/data-policy"
  "https://www.usgs.gov/core-science-systems/hdds/data-policy"
)
AWS_REGISTRY_URLS=(
  "https://registry.opendata.aws/usgs-landsat/"
  "https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/usgs-landsat.yaml"
)
mkdir -p "$RIGHTS_DIR"

fetch_page() {  # fetch_page <url> <out> <max_time>
  local url="$1" out="$2" max_time="$3" meta=""
  rm -f "$out.part" "$out.part.meta"
  if meta="$(curl --globoff -fsSL --retry 2 --retry-all-errors --retry-delay 5 --connect-timeout 20 \
      --max-time "$max_time" --max-filesize 20000000 -A "$UA" -o "$out.part" -w '%{http_code} %{url_effective}' "$url")"; then
    printf '%s\t%s\t%s\n' "$url" "${meta#* }" "${meta%% *}" > "$out.part.meta"
    echo "rights_fetch url=$url effective=${meta#* } http=${meta%% *} bytes=$(stat -c %s "$out.part")"
    return 0
  fi
  echo "WARN: rights fetch failed url=$url (${meta:-no response})" >&2
  rm -f "$out.part" "$out.part.meta"
  return 1
}

capture() {  # capture <file> <kind> <max_time> <url>...
  local name="$1" kind="$2" max_time="$3" out url
  shift 3
  out="$RIGHTS_DIR/$name"
  if [ -s "$out" ] && [ -s "$out.meta" ] && python3 "$RIGHTS_CHECK" "$kind" "$out" > /dev/null; then
    echo "rights_reuse file=$name"
    return 0
  fi
  rm -f "$out" "$out.meta"
  for url in "$@"; do
    if fetch_page "$url" "$out" "$max_time"; then
      if python3 "$RIGHTS_CHECK" "$kind" "$out.part"; then
        mv "$out.part.meta" "$out.meta"
        mv "$out.part" "$out"
        return 0
      fi
      echo "WARN: $kind check failed for $url" >&2
      rm -f "$out.part" "$out.part.meta"
    fi
  done
  return 1
}

if ! capture "mpc_collection_landsat-c2-l2.json" mpc 120 "$MPC_COLLECTION_URL"; then
  echo "FATAL: could not capture a Planetary Computer collection JSON that passes its check" >&2
  exit 1
fi
grants=0
# usgs.gov frequently answers curl with a CloudFront 403 (seen 2026-12-21);
# the USGS-managed AWS registry entry is the reachable alternative.
if capture "usgs_data_policy.html" usgs 45 "${USGS_POLICY_URLS[@]}"; then
  grants=$((grants + 1))
else
  echo "note: USGS data policy page not captured this run (usgs.gov unreachable or changed)"
fi
if capture "usgs_landsat_open_data_registry.txt" aws 60 "${AWS_REGISTRY_URLS[@]}"; then
  grants=$((grants + 1))
else
  echo "note: AWS Open Data Registry USGS Landsat entry not captured this run"
fi
if [ "$grants" -lt 1 ]; then
  echo "FATAL: no grant document (USGS data policy or USGS Landsat registry entry) passed its check" >&2
  exit 1
fi

printf 'file\tkind\trequested_url\teffective_url\thttp_code\tsize_bytes\tsha256\tcheck\n' > "$RIGHTS_RECEIPTS.tmp"
for entry in "mpc_collection_landsat-c2-l2.json:mpc" "usgs_data_policy.html:usgs" "usgs_landsat_open_data_registry.txt:aws"; do
  name="${entry%%:*}"
  kind="${entry##*:}"
  out="$RIGHTS_DIR/$name"
  [ -s "$out" ] || continue
  IFS=$'\t' read -r requested effective code < "$out.meta"
  python3 "$RIGHTS_CHECK" "$kind" "$out" > /dev/null || { echo "FATAL: saved $name no longer passes its check" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\tok\n' "$name" "$kind" "$requested" "$effective" "$code" \
    "$(stat -c %s "$out")" "$(sha256sum "$out" | cut -d ' ' -f1)" >> "$RIGHTS_RECEIPTS.tmp"
done
mv "$RIGHTS_RECEIPTS.tmp" "$RIGHTS_RECEIPTS"
echo "rights_receipts:"
cat "$RIGHTS_RECEIPTS"

# ---- ST_CDIST COGs ----------------------------------------------------------
sas_query=""
sas_time=0
refresh_sas() {
  local now attempt
  now="$(date +%s)"
  if [ -n "$sas_query" ] && [ $((now - sas_time)) -le 900 ]; then
    return 0
  fi
  for attempt in 1 2 3 4 5; do
    if curl --globoff -fsSL --retry 3 --retry-all-errors --retry-delay 3 --connect-timeout 30 --max-time 60 \
        -A "$UA" -o "$DOWNLOAD_DIR/.sas.json" "$SAS_ENDPOINT" \
        && sas_query="$(python3 "$HELPER" sas "$DOWNLOAD_DIR/.sas.json")"; then
      rm -f "$DOWNLOAD_DIR/.sas.json"
      sas_time="$now"
      echo "sas_ok account=landsateuwest container=landsat-c2"
      return 0
    fi
    rm -f "$DOWNLOAD_DIR/.sas.json"
    echo "WARN: SAS token request failed (attempt $attempt); backing off" >&2
    sleep $((attempt * 10))
  done
  echo "FATAL: could not obtain an anonymous Planetary Computer SAS token" >&2
  exit 1
}

md5_b64() {
  python3 - "$1" <<'PY'
import base64, hashlib, sys
h = hashlib.md5()
with open(sys.argv[1], "rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        h.update(chunk)
print(base64.b64encode(h.digest()).decode())
PY
}

# file_ok PATH SIZE MD5 ROWS COLS: exact size and Azure Content-MD5, TIFF
# magic, IFD-0 structure (int16, SampleFormat 2, Deflate, Predictor 1, tiled,
# no sparse tiles, GDAL_NODATA -9999) equal to the pinned shape, and every
# IFD-0 tile inflates to exactly tile_w * tile_h * 2 bytes.
file_ok() {
  local f="$1" size="$2" md5="$3" rows="$4" cols="$5" report
  [ -f "$f" ] || return 1
  [ "$(stat -c %s "$f")" = "$size" ] || { echo "size mismatch $f" >&2; return 1; }
  [ "$(md5_b64 "$f")" = "$md5" ] || { echo "md5 mismatch $f" >&2; return 1; }
  [ "$(od -An -tx1 -N4 "$f" | tr -d ' \n')" = "49492a00" ] || { echo "not a little-endian TIFF $f" >&2; return 1; }
  python3 "$COG" validate "$f" > "$f.validation.json.tmp" || { rm -f "$f.validation.json.tmp"; return 1; }
  report="$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["width"], d["height"])' "$f.validation.json.tmp")"
  if [ "$report" != "$cols $rows" ]; then
    echo "IFD0 shape $report != pinned $cols $rows for $f" >&2
    rm -f "$f.validation.json.tmp"
    return 1
  fi
  mv "$f.validation.json.tmp" "$f.validation.json"
}

fetched=0
cached=0
while IFS=$'\t' read -r region label wpath wrow target item_id product platform when cloud land sun prows pcols candidates url size md5 of oz og om; do
  [ "$region" != "region_id" ] || continue
  out="$RASTER_DIR/${url##*/}"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && file_ok "$out" "$size" "$md5" "$prows" "$pcols"; then
    cached=$((cached + 1))
    echo "cache_hit product=$product bytes=$size"
    continue
  fi
  rm -f "$out" "$out.validation.json"
  part="$out.part"
  for attempt in 1 2 3 4; do
    part_size=0
    [ -f "$part" ] && part_size="$(stat -c %s "$part")"
    if [ "$part_size" -gt "$size" ]; then
      rm -f "$part"
      part_size=0
    fi
    if [ "$part_size" -lt "$size" ]; then
      refresh_sas
      echo "fetch product=$product region=$region bytes=$size resume_from=$part_size attempt=$attempt"
      curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 -A "$UA" \
        -sS -o "$part" "${url}?${sas_query}" \
        || echo "WARN: curl exited non-zero product=$product attempt=$attempt (partial kept for resume)" >&2
      part_size=0
      [ -f "$part" ] && part_size="$(stat -c %s "$part")"
      if [ "$part_size" -lt "$size" ]; then
        sas_query=""  # force a fresh SAS for the retry
      fi
    fi
    if [ "$part_size" -eq "$size" ]; then
      if file_ok "$part" "$size" "$md5" "$prows" "$pcols"; then
        mv "$part.validation.json" "$out.validation.json"
        mv "$part" "$out"
        break
      fi
      echo "WARN: complete file failed validation product=$product attempt=$attempt; discarding" >&2
      rm -f "$part" "$part.validation.json"
    fi
    sleep $((attempt * 10))
  done
  if ! [ -f "$out" ] || ! [ -f "$out.validation.json" ]; then
    echo "FATAL: could not obtain a valid copy of product=$product (rerun resumes any partial)" >&2
    exit 1
  fi
  fetched=$((fetched + 1))
  echo "validated product=$product bytes=$size md5=$md5"
done < "$PLAN"
sas_query=""

receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'product_id\tfile\tsize_bytes\tcontent_md5_b64\tsha256\n' > "$receipts.tmp"
count=0
total=0
while IFS=$'\t' read -r region label wpath wrow target item_id product platform when cloud land sun prows pcols candidates url size md5 of oz og om; do
  [ "$region" != "region_id" ] || continue
  out="$RASTER_DIR/${url##*/}"
  printf '%s\t%s\t%s\t%s\t%s\n' "$product" "${url##*/}" "$size" "$md5" "$(sha256sum "$out" | cut -d ' ' -f1)" >> "$receipts.tmp"
  count=$((count + 1))
  total=$((total + size))
done < "$PLAN"
mv "$receipts.tmp" "$receipts"
cat "$receipts"

present="$(find "$RASTER_DIR" -maxdepth 1 -type f -name 'LC0[89]_L2SP_*_ST_CDIST.TIF' | wc -l | tr -d ' ')"
on_disk="$(find "$RASTER_DIR" -maxdepth 1 -type f -name 'LC0[89]_L2SP_*_ST_CDIST.TIF' -printf '%s\n' | awk '{s += $1} END {print s + 0}')"
if [ "$present" -ne "$count" ] || [ "$on_disk" -ne "$total" ]; then
  echo "FATAL: plan has $count files / $total bytes but $present files / $on_disk bytes are present" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count fetched=$fetched cached=$cached bytes=$total"
