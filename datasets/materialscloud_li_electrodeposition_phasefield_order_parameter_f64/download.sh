#!/usr/bin/env bash
# Download the pinned Materials Cloud Archive phase-field HDF5 files (333K, 328K)
# of record wdb6d-y2096 (doi:10.24435/materialscloud:pb-vt), validating the
# live record license/identity and each file's size, MD5 and HDF5 signature.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="materialscloud_li_electrodeposition_phasefield_order_parameter_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RECORD_URL="https://archive.materialscloud.org/api/records/wdb6d-y2096"
FILE_URL="$RECORD_URL/files"
UA="openzl-public-datasets-collection/1.0 (materialscloud phase-field recipe)"

# name size md5 (from the record's file API, 2026-12-22)
FILES=(
  "README.md 3429 65a01a77f3c515174386305342556dfd"
  "333K.h5 471700297 b67762937a1a24321f8490cb10b3ea8e"
  "328K.h5 549365352 ff8e1ecd42453fddae36c5b1884cff64"
)

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Record metadata: identity, license, and the pinned file sizes / checksums.
rm -f "$DOWNLOAD_DIR/record.json.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" -H "Accept: application/json" \
  --output "$DOWNLOAD_DIR/record.json.part" "$RECORD_URL"
mv "$DOWNLOAD_DIR/record.json.part" "$DOWNLOAD_DIR/record.json"
rm -f "$DOWNLOAD_DIR/files.json.part"
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" -H "Accept: application/json" \
  --output "$DOWNLOAD_DIR/files.json.part" "$FILE_URL"
mv "$DOWNLOAD_DIR/files.json.part" "$DOWNLOAD_DIR/files.json"

python3 -I - "$DOWNLOAD_DIR/record.json" "$DOWNLOAD_DIR/files.json" "${FILES[@]}" <<'PY'
import json
import sys

record = json.load(open(sys.argv[1], encoding="utf-8"))
files = json.load(open(sys.argv[2], encoding="utf-8"))
pinned = [line.split() for line in sys.argv[3:]]
if record.get("id") != "wdb6d-y2096":
    raise SystemExit(f"unexpected record id {record.get('id')!r}")
doi = record.get("pids", {}).get("doi", {}).get("identifier")
if doi != "10.24435/materialscloud:pb-vt":
    raise SystemExit(f"unexpected DOI {doi!r}")
meta = record.get("metadata", {})
title = meta.get("title", "")
if "Phase-field investigation of lithium electrodeposition" not in title:
    raise SystemExit(f"unexpected title {title!r}")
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
print(f"metadata_ok record=wdb6d-y2096 doi={doi} license=cc-by-4.0 files_pinned={len(pinned)}")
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
  if check_file "$part" "$size" "$md5"; then
    mv "$part" "$dest"
    echo "completed_partial $name bytes=$size md5=$md5"
    continue
  fi
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$size" ]; then
    echo "complete-size partial for $name fails MD5; restarting"
    rm -f "$part"
  fi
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
  mv "$part" "$dest"
  echo "downloaded $name bytes=$size md5=$md5"
done

# 2. Semantic validation: README identity and HDF5 v0 superblock with matching EOF.
grep -q "Phase-field investigation of lithium electrodeposition" "$DOWNLOAD_DIR/README.md" || {
  echo "FATAL: README.md does not identify the phase-field dataset" >&2; exit 1; }
for spec in "${FILES[@]}"; do
  read -r name size md5 <<<"$spec"
  case "$name" in *.h5) ;; *) continue ;; esac
  python3 -I - "$DOWNLOAD_DIR/$name" "$size" <<'PY'
import struct
import sys

path, size = sys.argv[1], int(sys.argv[2])
with open(path, "rb") as fh:
    sb = fh.read(96)
if sb[:8] != b"\x89HDF\r\n\x1a\n" or sb[8] != 0:
    raise SystemExit(f"{path}: not an HDF5 superblock-v0 file")
eof = struct.unpack_from("<Q", sb, 40)[0]
if eof != size:
    raise SystemExit(f"{path}: superblock EOF {eof} != {size}")
print(f"hdf5_ok {path.rsplit('/', 1)[-1]} eof={eof}")
PY
  echo "sha256 $(sha256sum "$DOWNLOAD_DIR/$name")"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID"
