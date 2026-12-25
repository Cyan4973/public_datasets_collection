#!/usr/bin/env bash
# Download the pinned RADARSAT-1 ScanSAR Wide B (ASF Level-1 GRF, HH, 50 m)
# Cloud-Optimized GeoTIFFs listed in $RECIPE_DIR/sources.tsv from the public
# AWS Open Data bucket radarsat-r1-l1-cog (anonymous HTTPS), plus the rights
# evidence (AWS Open Data Registry entry and the OGL-Canada licence page).
#
# sources.tsv was resolved by scripts/discover.py (metadata only: listings,
# HEAD, 64 KiB header range GETs) and pins per scene the object key, size,
# S3 ETag (multipart with 8 MiB parts, or plain MD5 for single-part uploads) and the sha256 of the first 64 KiB.
#
# A file is accepted only if: exact size, recomputed S3 ETag equal to
# the pin (plain MD5 or 8 MiB-part multipart form), header sha256 equal to the pin, and the COG structure check
# (rs1_cog.scene_info on the full file: GDAL COG layout, IFD0 full resolution
# 11000 x 11000 uint8 LZW predictor 1 512 px tiles, ASF facility, RSAT-1,
# 50 m pixel/line spacing, HH, all IFD0 tiles inside the file).
# Network I/O is curl only; Python only validates.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="aws_radarsat1_asf_swb_arctic_seaice_scansar_amplitude_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
SCENE_DIR="$DOWNLOAD_DIR/scenes"
RIGHTS_DIR="$DOWNLOAD_DIR/rights"
mkdir -p "$LOG_DIR" "$SCENE_DIR" "$RIGHTS_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

UA="openzl-public-datasets/1.0 ($DATASET_ID)"
BUCKET_URL="https://radarsat-r1-l1-cog.s3.amazonaws.com"
PINNED="$RECIPE_DIR/sources.tsv"
COG="$RECIPE_DIR/scripts/rs1_cog.py"
RIGHTS_CHECK="$RECIPE_DIR/scripts/rights_check.py"
EXPECTED_SCENES=8
EXPECTED_BYTES=797370575
export PYTHONDONTWRITEBYTECODE=1

python3 "$COG" selftest

[ -f "$PINNED" ] || { echo "FATAL: missing pinned plan $PINNED" >&2; exit 1; }
python3 - "$PINNED" "$EXPECTED_SCENES" "$EXPECTED_BYTES" <<'PY'
import csv, re, sys
path, want_n, want_bytes = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
with open(path, encoding="utf-8", newline="") as fh:
    rows = list(csv.DictReader(fh, delimiter="\t"))
key_re = re.compile(r"(\d{4})/(\d{1,2})/RS1_(\d{5})_SWB_F(\d{3})_(\d{8})_(\d{6})_HH_GRF\.tif")
total = 0
for r in rows:
    m = key_re.fullmatch(r["key"])
    if not m:
        raise SystemExit(f"FATAL: {r['key']} is not an ASF RS1_*_SWB_*_HH_GRF.tif key")
    if (m.group(3), m.group(4), m.group(5), m.group(6)) != (r["orbit"], r["frame"], r["acq_date"], r["acq_time"]):
        raise SystemExit(f"FATAL: {r['key']} fields differ from the key")
    if not re.fullmatch(r"[0-9a-f]{32}(-\d+)?", r["etag"]) or not re.fullmatch(r"[0-9a-f]{64}", r["header_sha256_64k"]):
        raise SystemExit(f"FATAL: {r['key']} malformed etag/header hash")
    if not 60_000_000 <= int(r["size_bytes"]) <= 140_000_000 or (r["width"], r["height"]) != ("11000", "11000"):
        raise SystemExit(f"FATAL: {r['key']} implausible size/canvas")
    if float(r["gcp_lat_min"]) < 76.5:
        raise SystemExit(f"FATAL: {r['key']} canvas reaches south of 76.5 N")
    total += int(r["size_bytes"])
if len({r["scene_id"] for r in rows}) != len(rows) or len({r["key"] for r in rows}) != len(rows):
    raise SystemExit("FATAL: duplicate scenes in plan")
if (len(rows), total) != (want_n, want_bytes):
    raise SystemExit(f"FATAL: plan has {len(rows)} scenes/{total} bytes, pinned {want_n}/{want_bytes}")
print(f"plan_ok scenes={len(rows)} bytes={total}")
PY
cp "$PINNED" "$DOWNLOAD_DIR/download_plan.tsv"

# ---- rights evidence (blocking; before any raster transfer) -----------------
fetch_doc() {  # fetch_doc <kind> <file> <url>...
  local kind="$1" name="$2" out url code
  shift 2
  out="$RIGHTS_DIR/$name"
  if [ -s "$out" ] && [ -s "$out.url" ] && python3 "$RIGHTS_CHECK" "$kind" "$out" > /dev/null; then
    echo "rights_reuse $name"
    return 0
  fi
  for url in "$@"; do
    rm -f "$out.part"
    if code="$(curl --globoff -fsSL --retry 3 --retry-all-errors --retry-delay 5 --connect-timeout 20 --max-time 90 \
        --max-filesize 20000000 -A "$UA" -o "$out.part" -w '%{http_code} %{url_effective}' "$url")" \
        && python3 "$RIGHTS_CHECK" "$kind" "$out.part"; then
      mv "$out.part" "$out"
      printf '%s\t%s\n' "$url" "$code" > "$out.url"
      return 0
    fi
    echo "WARN: $kind document not captured from $url (${code:-no response})" >&2
    rm -f "$out.part"
  done
  return 1
}
fetch_doc registry aws_open_data_registry_radarsat-1.yaml \
  "https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/radarsat-1.yaml" \
  || { echo "FATAL: AWS Open Data Registry RADARSAT-1 entry (licence statement) not captured" >&2; exit 1; }
fetch_doc ogl open_government_licence_canada.html \
  "https://open.canada.ca/en/open-government-licence-canada" \
  || { echo "FATAL: OGL-Canada licence text not captured" >&2; exit 1; }
printf 'file\tkind\turl\thttp\tsize_bytes\tsha256\n' > "$DOWNLOAD_DIR/rights_receipts.tsv.tmp"
for entry in aws_open_data_registry_radarsat-1.yaml:registry open_government_licence_canada.html:ogl; do
  name="${entry%%:*}"; kind="${entry##*:}"; f="$RIGHTS_DIR/$name"
  IFS=$'\t' read -r url code < "$f.url"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$name" "$kind" "$url" "${code%% *}" "$(stat -c %s "$f")" \
    "$(sha256sum "$f" | cut -d ' ' -f1)" >> "$DOWNLOAD_DIR/rights_receipts.tsv.tmp"
done
mv "$DOWNLOAD_DIR/rights_receipts.tsv.tmp" "$DOWNLOAD_DIR/rights_receipts.tsv"
cat "$DOWNLOAD_DIR/rights_receipts.tsv"

# ---- scenes -----------------------------------------------------------------
# file_ok <file> <size> <etag> <header_sha256> <data_start> <data_end>
file_ok() {
  local f="$1" size="$2" etag="$3" hsha="$4" ds="$5" de="$6"
  [ -f "$f" ] || return 1
  [ "$(stat -c %s "$f")" = "$size" ] || { echo "size mismatch $f" >&2; return 1; }
  [ "$(python3 "$COG" etag "$f" "$etag")" = "$etag" ] || { echo "S3 ETag mismatch $f" >&2; return 1; }
  [ "$(head -c 65536 "$f" | sha256sum | cut -d ' ' -f1)" = "$hsha" ] || { echo "header sha256 mismatch $f" >&2; return 1; }
  python3 - "$COG" "$f" "$ds" "$de" <<'PY' || return 1
import importlib.util, sys
spec = importlib.util.spec_from_file_location("rs1_cog", sys.argv[1])
cog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cog)
data = open(sys.argv[2], "rb").read()
try:
    info = cog.scene_info(data)
except cog.TiffError as exc:
    raise SystemExit(f"COG structure check failed for {sys.argv[2]}: {exc}")
if (info["width"], info["height"]) != (11000, 11000):
    raise SystemExit(f"{sys.argv[2]}: canvas {info['width']}x{info['height']}")
if (info["data_start"], info["data_end"]) != (int(sys.argv[3]), int(sys.argv[4])) or info["data_end"] > len(data):
    raise SystemExit(f"{sys.argv[2]}: IFD0 tile span differs from the pin")
PY
}

fetched=0
cached=0
while IFS=$'\t' read -r scene_id key size etag lastmod hsha orbit frame adate atime odir centre gclat gmin gmax width height ds de rest; do
  [ "$scene_id" != "scene_id" ] || continue
  out="$SCENE_DIR/$(basename "$key")"
  url="$BUCKET_URL/$key"
  if [ "${FORCE_DOWNLOAD:-0}" != 1 ] && file_ok "$out" "$size" "$etag" "$hsha" "$ds" "$de" 2>/dev/null; then
    cached=$((cached + 1))
    echo "cache_hit scene=$scene_id"
    continue
  fi
  rm -f "$out"
  part="$out.part"
  for attempt in 1 2 3 4; do
    have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
    [ "$have" -le "$size" ] || { rm -f "$part"; have=0; }
    if [ "$have" -lt "$size" ]; then
      echo "fetch scene=$scene_id key=$key bytes=$size resume_from=$have attempt=$attempt"
      curl --globoff -fL -C - --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
        --speed-limit 1024 --speed-time 120 -A "$UA" -sS -o "$part" "$url" \
        || echo "WARN: curl exited non-zero for $key (partial kept for resume)" >&2
      have=0; [ -f "$part" ] && have="$(stat -c %s "$part")"
    fi
    if [ "$have" -eq "$size" ]; then
      if file_ok "$part" "$size" "$etag" "$hsha" "$ds" "$de"; then
        mv "$part" "$out"
        break
      fi
      echo "WARN: complete $key failed validation (attempt $attempt); discarding" >&2
      rm -f "$part"
    fi
    sleep $((attempt * 10))
  done
  [ -f "$out" ] || { echo "FATAL: no valid copy of $key (rerun resumes)" >&2; exit 1; }
  fetched=$((fetched + 1))
  echo "validated scene=$scene_id bytes=$size etag=$etag"
done < "$PINNED"

receipts="$DOWNLOAD_DIR/download_receipts.tsv"
printf 'scene_id\tfile\tsize_bytes\tetag\tsha256\n' > "$receipts.tmp"
count=0; total=0
while IFS=$'\t' read -r scene_id key size etag rest; do
  [ "$scene_id" != "scene_id" ] || continue
  f="$SCENE_DIR/$(basename "$key")"
  printf '%s\t%s\t%s\t%s\t%s\n' "$scene_id" "$(basename "$key")" "$size" "$etag" \
    "$(sha256sum "$f" | cut -d ' ' -f1)" >> "$receipts.tmp"
  count=$((count + 1)); total=$((total + size))
done < "$PINNED"
mv "$receipts.tmp" "$receipts"
present="$(find "$SCENE_DIR" -maxdepth 1 -type f -name 'RS1_*_SWB_*_HH_GRF.tif' | wc -l | tr -d ' ')"
on_disk="$(find "$SCENE_DIR" -maxdepth 1 -type f -name 'RS1_*_SWB_*_HH_GRF.tif' -printf '%s\n' | awk '{s+=$1} END {print s+0}')"
if [ "$present" -ne "$count" ] || [ "$on_disk" -ne "$total" ] || [ "$total" -ne "$EXPECTED_BYTES" ]; then
  echo "FATAL: plan $count files/$total bytes, on disk $present files/$on_disk bytes, pinned $EXPECTED_BYTES" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count fetched=$fetched cached=$cached bytes=$total"
