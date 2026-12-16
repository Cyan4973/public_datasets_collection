#!/usr/bin/env bash
# Fetch the 162 pinned Parker Solar Probe WISPR-Inner L1 FITS frames (2x2 binned 960x1024
# int32, NSUMEXP 5, LOW gain, V1; 18 frames within +-36 h of each perihelion of encounters
# 6-14, 2020-09..2022-12) listed in sources.tsv from the anonymous NASA GSFC HelioCloud
# bucket (gov-nasa-hdrl-data1, SDAC holdings), plus, best effort, the NASA science-data
# license page as rights evidence. Every file is checked by scripts/check_payload.py
# (size, MD5 = pinned single-part ETag, FITS header regime, pinned header facts, zero
# padding, decoded min/max = DATAMIN/DATAMAX, no zero pixels) and its SHA-256 recorded in
# downloads/<id>/download_plan.tsv, which build.py and verify.py re-check.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="psp_wispr_inner_l1_binned_dn_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
FITS_DIR="$DOWNLOAD_DIR/fits"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
CHECK="$RECIPE_DIR/scripts/check_payload.py"
BUCKET_URL="https://gov-nasa-hdrl-data1.s3.amazonaws.com"
EXPECTED_FILES=162
FILE_SIZE=3954240
EXPECTED_BYTES=$((EXPECTED_FILES * FILE_SIZE))
LICENSE_URL="https://science.data.nasa.gov/about/license"
UA="openzl-public-datasets-psp-wispr/1.0"

mkdir -p "$FITS_DIR" "$DOWNLOAD_DIR/evidence" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Inventory sanity: count, uniqueness, key shape, filename = key basename, size and ETag shape,
# 18 frames for each of the nine encounters.
SOURCES="$SOURCES" EXPECTED_FILES="$EXPECTED_FILES" FILE_SIZE="$FILE_SIZE" python3 -I - <<'PY'
import collections, csv, os, re
rows = list(csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t"))
key_re = re.compile(r"^sdac/psp_wispr/fits/L1/(20\d{6})/psp_L1_wispr_\1T\d{6}_V1_\d{4}\.fits$")
if len(rows) != int(os.environ["EXPECTED_FILES"]) or len({r["key"] for r in rows}) != len(rows):
    raise SystemExit("pinned source count changed or duplicated")
for r in rows:
    if not key_re.match(r["key"]) or r["key"].rsplit("/", 1)[1] != r["filename"]:
        raise SystemExit(f"unsafe or malformed pinned key: {r['key']}")
    if r["size_bytes"] != os.environ["FILE_SIZE"] or not re.fullmatch(r"[0-9a-f]{32}", r["md5_etag"]):
        raise SystemExit(f"malformed size/ETag pin for {r['filename']}")
enc = collections.Counter(r["encounter"] for r in rows)
if sorted(enc) != [f"E{i:02d}" for i in range(6, 15)] or set(enc.values()) != {18}:
    raise SystemExit(f"unexpected encounter spread {dict(enc)}")
print(f"source_inventory=ok files={len(rows)} encounters={len(enc)}")
PY

# Rights evidence (best effort, warn-only).
lic="$DOWNLOAD_DIR/evidence/nasa_science_data_license.html"
if curl --fail --silent --show-error --location --retry 2 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" --output "$lic.part" "$LICENSE_URL"; then
  mv "$lic.part" "$lic"
  if grep -q "licensed as Creative Commons Zero" "$lic"; then
    echo "evidence_ok url=$LICENSE_URL sha256=$(sha256sum "$lic" | awk '{print $1}')"
  else
    echo "WARNING license page fetched but 'licensed as Creative Commons Zero' not found; review $lic"
  fi
else
  rm -f "$lic.part"
  echo "WARNING evidence_unavailable url=$LICENSE_URL (transport failure); rights rest on the manifest citation"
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
  target="$FITS_DIR/$filename"
  sha=""
  if [[ -s "$target" ]]; then
    if [[ "$(stat -c %s "$target")" != "$size_bytes" ]] \
      || ! sha="$(python3 -I "$CHECK" "$target" "$SOURCES" "$filename" </dev/null)"; then
      echo "stale_or_invalid_cache file=$filename; refetching"
      rm -f "$target"
    fi
  fi
  if [[ ! -s "$target" ]]; then
    if [[ -s "$target.part" ]] && (( $(stat -c %s "$target.part") > size_bytes )); then
      rm -f "$target.part"
    fi
    # A .part that already has the pinned size is validated as-is (resuming would 416).
    if [[ ! -s "$target.part" ]] || (( $(stat -c %s "$target.part") < size_bytes )); then
      curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 5000000 \
        --user-agent "$UA" --output "$target.part" "$BUCKET_URL/$key" </dev/null
    fi
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "FATAL size mismatch file=$filename expected=$size_bytes actual=$actual" >&2
      rm -f "$target.part"
      exit 1
    fi
    if ! sha="$(python3 -I "$CHECK" "$target.part" "$SOURCES" "$filename" </dev/null)"; then
      echo "FATAL semantic validation failed file=$filename" >&2
      rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
    fetched=$((fetched + 1))
    echo "fetched file=$filename md5=$md5 sha256=$sha"
  fi
  printf '%s\t%s\t%s\t%s\n' "$filename" "$size_bytes" "$md5" "$sha" >> "$plan.part"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < <(awk -F'\t' 'NR > 1 {print $1 "|" $2 "|" $3 "|" $4}' "$SOURCES")
mv "$plan.part" "$plan"

# Drop FITS files in this recipe's own download directory that are no longer pinned.
while IFS= read -r stale; do
  echo "removing_unpinned file=$(basename "$stale")"
  rm -f "$stale"
done < <(SOURCES="$SOURCES" FITS_DIR="$FITS_DIR" python3 -I - <<'PY'
import csv, os
from pathlib import Path
pinned = {r["filename"] for r in csv.DictReader(open(os.environ["SOURCES"], newline=""), delimiter="\t")}
for p in sorted(Path(os.environ["FITS_DIR"]).glob("psp_L1_wispr_*")):
    if p.name.removesuffix(".part") not in pinned:
        print(p)
PY
)

if [[ "$count" != "$EXPECTED_FILES" || "$bytes" != "$EXPECTED_BYTES" ]]; then
  echo "FATAL unexpected selection totals files=$count bytes=$bytes (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes fetched_now=$fetched"
