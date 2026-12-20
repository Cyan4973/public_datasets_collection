#!/usr/bin/env bash
# Fetch the pinned GOLD L1A Channel-A one-minute photon-list netCDF4 files listed in
# sources.tsv from the anonymous NASA GSFC HelioCloud bucket (gov-nasa-hdrl-data1,
# CDAWeb mirror under spdf/cdaweb/data/gold/level1a/), plus, best effort, the NASA
# Science Data license page as rights evidence. Each file is checked for exact size,
# MD5 (= single-part S3 ETag) and GOLD L1A CHA netCDF4 structure before it is kept.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nasa_heliocloud_gold_l1a_cha_photon_x_pixel_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
NC_DIR="$DOWNLOAD_DIR/nc"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BUCKET_URL="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
LICENSE_URL="https://science.data.nasa.gov/about/license"
EXPECTED_FILES=120
EXPECTED_BYTES=762344025
UA="openzl-public-datasets-gold-l1a/1.0"

mkdir -p "$NC_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Inventory sanity: count, total size, key shape, filename = key basename, MD5 shape.
SOURCES="$SOURCES" EXPECTED_FILES="$EXPECTED_FILES" EXPECTED_BYTES="$EXPECTED_BYTES" python3 - <<'PY'
import csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
key_re = re.compile(r"^spdf/cdaweb/data/gold/level1a/(\d{4})/(\d{3})/GOLD_L1A_CHA_\1_\2_\d{2}_\d{2}_v\d{2}_r\d{2}\.nc$")
if len(rows) != int(os.environ["EXPECTED_FILES"]) or len({r["key"] for r in rows}) != len(rows):
    raise SystemExit("pinned source count changed or duplicated")
if sum(int(r["size_bytes"]) for r in rows) != int(os.environ["EXPECTED_BYTES"]):
    raise SystemExit("pinned aggregate size changed")
for r in rows:
    if not key_re.match(r["key"]) or r["key"].rsplit("/", 1)[1] != r["filename"]:
        raise SystemExit(f"unsafe or malformed pinned key: {r['key']}")
    if not re.fullmatch(r"[0-9a-f]{32}", r["md5_etag"]):
        raise SystemExit(f"malformed MD5 pin for {r['filename']}")
print(f"source_inventory=ok files={len(rows)} bytes={sum(int(r['size_bytes']) for r in rows)}")
PY

# Rights evidence (best effort, warn-only).
evidence="$DOWNLOAD_DIR/evidence/nasa_science_data_license.html"
if curl --fail --silent --show-error --location --retry 2 --retry-delay 3 --max-time 120 \
  --max-filesize 5000000 --user-agent "$UA" --output "$evidence.part" "$LICENSE_URL"; then
  mv "$evidence.part" "$evidence"
  if grep -q "Creative Commons Zero" "$evidence"; then
    echo "evidence_ok url=$LICENSE_URL sha256=$(sha256sum "$evidence" | awk '{print $1}')"
  else
    echo "WARNING evidence fetched but 'Creative Commons Zero' not found; review $evidence"
  fi
else
  rm -f "$evidence.part"
  echo "WARNING evidence_unavailable url=$LICENSE_URL; rights rest on the manifest citation"
fi

# Liveness: one-byte range GET on the first pinned object.
first_key="$(awk -F'\t' 'NR==2 {print $2}' "$SOURCES")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$BUCKET_URL/$first_key"
echo "liveness_ok key=$first_key"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'filename\tsize_bytes\tmd5_etag\tsha256\n' > "$plan.part"
count=0
bytes=0
fetched=0
while IFS='|' read -r filename key size_bytes md5; do
  target="$NC_DIR/$filename"
  sha=""
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" != "$size_bytes" ]] \
      || ! sha="$(python3 "$CHECK" "$target" "$SOURCES" "$filename" </dev/null)"; then
      echo "stale_or_invalid_cache file=$filename; refetching"
      rm -f "$target"
    else
      echo "cached file=$filename"
    fi
  fi
  if [[ ! -s "$target" ]]; then
    if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") > size_bytes )); then
      rm -f "$target.part"
    fi
    if [[ ! -s "$target.part" ]] || (( $(stat -c %s "$target.part") < size_bytes )); then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 40000000 \
        --user-agent "$UA" --output "$target.part" "$BUCKET_URL/$key" </dev/null
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 "$CHECK" "$target.part" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$filename bytes=$size_bytes md5=$md5"
  fi
  printf '%s\t%s\t%s\t%s\n' "$filename" "$size_bytes" "$md5" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $3 "|" $4}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop files in this recipe's own download directory that are no longer pinned.
while IFS= read -r stale; do
  echo "removing_unpinned file=$(basename "$stale")"
  rm -f "$stale"
done < <(SOURCES="$SOURCES" NC_DIR="$NC_DIR" python3 - <<'PY'
import csv, os
from pathlib import Path
pinned = {r["filename"] for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")}
for p in sorted(Path(os.environ["NC_DIR"]).glob("GOLD_L1A_CHA_*.nc*")):
    if p.name.removesuffix(".part") not in pinned:
        print(p)
PY
)

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
