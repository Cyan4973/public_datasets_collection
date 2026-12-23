#!/usr/bin/env bash
# Download the pinned TuTraSt zeolite/methane archive of Materials Cloud record
# bj9ac-bn156 (doi:10.24435/materialscloud:2019.0011/v1), validating the live
# record identity and license, each file's size and MD5, the zip CRCs and the
# pinned set of 115 <CODE>/<CODE>.cube members.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="materialscloud_tutrast_zeolite_methane_energy_grid_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RECORD_URL="https://archive.materialscloud.org/api/records/bj9ac-bn156"
FILE_URL="$RECORD_URL/files"
UA="openzl-public-datasets-collection/1.0 (materialscloud tutrast recipe)"

# name size md5 (record file API, 2026-12-23)
FILES=(
  "README.txt 1793 8e29acf176d83f6f4b9690e705e4abeb"
  "TuTraST_zeolite_methane.zip 301767510 d63ad75faf11376781bcdc3468b924b9"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Record metadata: identity, license, pinned sizes / checksums.
for pair in "record.json $RECORD_URL" "files.json $FILE_URL"; do
  read -r name url <<<"$pair"
  rm -f "$DOWNLOAD_DIR/$name.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" -H "Accept: application/json" \
    --output "$DOWNLOAD_DIR/$name.part" "$url"
  mv "$DOWNLOAD_DIR/$name.part" "$DOWNLOAD_DIR/$name"
done

python3 -I - "$DOWNLOAD_DIR/record.json" "$DOWNLOAD_DIR/files.json" "${FILES[@]}" <<'PY'
import json
import sys

record = json.load(open(sys.argv[1], encoding="utf-8"))
files = json.load(open(sys.argv[2], encoding="utf-8"))
pinned = [line.split() for line in sys.argv[3:]]
if record.get("id") != "bj9ac-bn156":
    raise SystemExit(f"unexpected record id {record.get('id')!r}")
doi = record.get("pids", {}).get("doi", {}).get("identifier")
if doi != "10.24435/materialscloud:2019.0011/v1":
    raise SystemExit(f"unexpected DOI {doi!r}")
meta = record.get("metadata", {})
if meta.get("title") != "TuTraST data for methane diffusion in IZA structures":
    raise SystemExit(f"unexpected title {meta.get('title')!r}")
rights = [r.get("id") for r in meta.get("rights", [])]
if rights != ["cc-by-4.0"]:
    raise SystemExit(f"record license changed: {rights!r}")
if not record.get("is_published") or record.get("is_draft"):
    raise SystemExit("record is not a published version")
entries = {e["key"]: e for e in files.get("entries", [])}
for name, size, md5 in pinned:
    e = entries.get(name)
    if e is None:
        raise SystemExit(f"file {name} no longer listed")
    if int(e.get("size", -1)) != int(size) or e.get("checksum") != f"md5:{md5}":
        raise SystemExit(f"file {name} changed: size={e.get('size')} checksum={e.get('checksum')}")
print(f"metadata_ok record=bj9ac-bn156 doi={doi} license=cc-by-4.0 files_pinned={len(pinned)}")
PY

check_file() {  # path size md5 -> 0 if valid
  local path="$1" size="$2" md5="$3"
  [ -f "$path" ] || return 1
  [ "$(stat -c %s "$path")" = "$size" ] || return 1
  [ "$(md5sum "$path" | cut -d' ' -f1)" = "$md5" ] || return 1
}

for spec in "${FILES[@]}"; do
  read -r name size md5 <<<"$spec"
  dest="$DOWNLOAD_DIR/$name"
  url="$FILE_URL/$name/content"
  if check_file "$dest" "$size" "$md5"; then
    echo "cache_hit $name bytes=$size md5=$md5"
    continue
  fi
  rm -f "$dest"
  part="$dest.part"
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$size" ]; then
    rm -f "$part"
  fi
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$size" ] && ! check_file "$part" "$size" "$md5"; then
    echo "complete-size partial for $name fails MD5; restarting"
    rm -f "$part"
  fi
  if ! check_file "$part" "$size" "$md5"; then
    echo "[$(date -Is)] fetching $name ($size bytes)"
    attempt=0
    until curl --fail --silent --show-error --location -C - \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
        --user-agent "$UA" --output "$part" "$url"; do
      attempt=$((attempt + 1))
      if [ "$attempt" -ge 5 ]; then
        echo "FATAL: repeated transfer failure for $name" >&2
        exit 1
      fi
      echo "transfer interrupted for $name (attempt $attempt); resuming"
      sleep 10
    done
    if ! check_file "$part" "$size" "$md5"; then
      echo "FATAL: $name size/MD5 mismatch (got $(stat -c %s "$part") bytes); removing partial" >&2
      rm -f "$part"
      exit 1
    fi
  fi
  mv "$part" "$dest"
  echo "downloaded $name bytes=$size md5=$md5"
done

# 2. Semantic validation: README identity, zip CRCs, pinned cube member set, ATN header.
grep -q "{name}.cube contains the energetic grid data \[kcal/mol\]" "$DOWNLOAD_DIR/README.txt" || {
  echo "FATAL: README.txt does not describe the TuTraSt cube energy grids" >&2; exit 1; }
python3 -I "$RECIPE_DIR/scripts/tutrast_cube.py" validate-zip --zip "$DOWNLOAD_DIR/TuTraST_zeolite_methane.zip"
echo "sha256 $(sha256sum "$DOWNLOAD_DIR/TuTraST_zeolite_methane.zip")"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
