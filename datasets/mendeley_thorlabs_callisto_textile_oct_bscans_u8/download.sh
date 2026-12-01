#!/usr/bin/env bash
# Download FabricOCTData.zip (347,783,181 bytes) of Mendeley Data kddwp4k7ff
# version 1 ("Optical coherence tomography image dataset of textile fabrics",
# CC BY 4.0) plus the small public API metadata used as licence evidence.
# The zip holds 1,476 Thorlabs Callisto OCT B-scan PNGs in 9 fabric folders.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_thorlabs_callisto_textile_oct_bscans_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MENDELEY_ID="kddwp4k7ff"
VERSION=1
FILE_ID="e1f045f7-3b4c-40ab-9ed2-12ccf27ff039"
ZIP_NAME="FabricOCTData.zip"
ZIP_SIZE=347783181
ZIP_SHA256="59a1ebe8cde80af3b92dd2334ab5e687b43355a3d4824761490ba5197aff3cb0"
API="https://data.mendeley.com/public-api/datasets/$MENDELEY_ID"
ZIP_URL="https://data.mendeley.com/public-files/datasets/$MENDELEY_ID/files/$FILE_ID/file_downloaded"
UA="openzl-public-datasets-textile-oct/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID mendeley=$MENDELEY_ID version=$VERSION"

small_get() {  # url dest
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 120 --max-filesize 5000000 \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
size_of() { stat -L -c %s "$1"; }
sha256_of() { sha256sum "$1" | awk '{print $1}'; }

# 1. Dataset record (identity, version, licence) and root file listing
#    (file id, size, sha256). Not hash-pinned: responses carry volatile fields.
small_get "$API?version=$VERSION" "$DOWNLOAD_DIR/dataset_v$VERSION.json"
small_get "$API/files?folder_id=root&version=$VERSION" "$DOWNLOAD_DIR/files_root_v$VERSION.json"
python3 -I - "$DOWNLOAD_DIR/dataset_v$VERSION.json" "$DOWNLOAD_DIR/files_root_v$VERSION.json" \
  "$FILE_ID" "$ZIP_NAME" "$ZIP_SIZE" "$ZIP_SHA256" <<'PY'
import json
import sys

meta_path, files_path, file_id, zip_name, zip_size, zip_sha = sys.argv[1:7]
meta = json.load(open(meta_path, encoding="utf-8"))
if meta.get("id") != "kddwp4k7ff" or int(meta.get("version", -1)) != 1:
    raise SystemExit(f"FATAL: unexpected dataset id/version {meta.get('id')!r}/{meta.get('version')!r}")
if not str(meta.get("name", "")).startswith("Optical coherence tomography image dataset of textile fabrics"):
    raise SystemExit(f"FATAL: dataset name changed: {meta.get('name')!r}")
if (meta.get("doi") or {}).get("id") != "10.17632/kddwp4k7ff.1":
    raise SystemExit(f"FATAL: DOI changed: {meta.get('doi')!r}")
lic = meta.get("data_licence") or {}
if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in str(lic.get("url", "")):
    raise SystemExit(f"FATAL: licence is {lic.get('short_name')!r} {lic.get('url')!r}, expected CC BY 4.0")
files = json.load(open(files_path, encoding="utf-8"))
if not isinstance(files, list) or len(files) != 1:
    raise SystemExit(f"FATAL: root listing should hold exactly one file, got {files!r:.300}")
entry = files[0]
details = entry.get("content_details") or {}
got = (entry.get("filename"), entry.get("id"), int(entry.get("size", -1)), details.get("sha256_hash"), entry.get("status"))
want = (zip_name, file_id, int(zip_size), zip_sha, "COMPLETED")
if got != want:
    raise SystemExit(f"FATAL: file listing {got} differs from pin {want}")
print(f"metadata_validation=ok dataset=kddwp4k7ff version=1 licence='CC BY 4.0' file={zip_name} bytes={zip_size}")
PY

# 2. The zip (resumable; the Mendeley URL redirects to signed S3 storage).
dest="$DOWNLOAD_DIR/$ZIP_NAME"
part="$dest.part"
if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$ZIP_SIZE" ] && [ "$(sha256_of "$dest")" = "$ZIP_SHA256" ]; then
  echo "cache_hit file=$ZIP_NAME"
else
  rm -f "$dest"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$ZIP_SIZE" ]; then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(size_of "$part")" != "$ZIP_SIZE" ]; then
    curl --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$ZIP_URL"
  fi
  got_size="$(size_of "$part")"
  got_sha="$(sha256_of "$part")"
  if [ "$got_size" != "$ZIP_SIZE" ] || [ "$got_sha" != "$ZIP_SHA256" ]; then
    echo "FATAL: $ZIP_NAME bytes=$got_size sha256=$got_sha expected bytes=$ZIP_SIZE sha256=$ZIP_SHA256; partial removed, re-run to fetch again" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$dest"
  echo "downloaded file=$ZIP_NAME bytes=$ZIP_SIZE"
fi

# 3. Semantic check: the zip's PNG members equal the pinned 1,476-member list
#    (name, size, CRC-32), and a sample of members parses as 512x512 8-bit RGB PNG.
python3 -I - "$RECIPE_DIR/scripts" "$dest" <<'PY'
import struct
import sys
import zipfile

sys.path.insert(0, sys.argv[1])
import oct_common as pins

members = pins.load_members()
with zipfile.ZipFile(sys.argv[2]) as archive:
    infos = archive.infolist()
    if len(infos) != pins.ZIP_ENTRIES:
        raise SystemExit(f"FATAL: zip has {len(infos)} entries, expected {pins.ZIP_ENTRIES}")
    got = sorted((i.filename, i.file_size, i.CRC) for i in infos if not pins.is_ignored_entry(i.filename))
    want = [(m["member"], m["size"], m["crc32"]) for m in members]
    if got != want:
        raise SystemExit(f"FATAL: zip PNG members differ from scripts/members.tsv ({len(got)} vs {len(want)})")
    for m in members[::150]:
        head = archive.read(m["member"])[:29]
        if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
            raise SystemExit(f"FATAL: {m['member']} is not a PNG")
        if struct.unpack(">IIBBBBB", head[16:29]) != (512, 512, 8, 2, 0, 0, 0):
            raise SystemExit(f"FATAL: {m['member']} IHDR {struct.unpack('>IIBBBBB', head[16:29])}")
print(f"zip_validation=ok png_members={len(members)} folders={len(pins.FOLDER_COUNTS)}")
PY
echo "[$(date -Is)] download done dataset=$DATASET_ID"
