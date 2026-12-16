#!/usr/bin/env bash
# Download the pinned USGS BBS 2026 release 50-StopData.zip (single file) plus
# the ScienceBase item JSON used to validate identity, CC0 rights, size and MD5.
#
# ScienceBase ignores HTTP Range requests, so `curl -C -` cannot resume (exit
# 33). Each attempt is therefore a full GET into a fresh .part file, guarded
# against stalls with --speed-limit/--speed-time rather than a hard --max-time.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="usgs_bbs_fifty_stop_bird_counts_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

ITEM_ID="6a0b0b0ab66b0188da36aedd"
ITEM_URL="https://www.sciencebase.gov/catalog/item/$ITEM_ID?format=json"
ZIP_NAME="50-StopData.zip"
ZIP_URL="https://www.sciencebase.gov/catalog/file/get/$ITEM_ID?f=__disk__5b%2F8f%2F57%2F5b8f5740e0f92c49ed2679cef4605399c7ca0b87"
ZIP_BYTES=68998320
ZIP_MD5="af3a5533a78a386760540f70d80cb240"
# SHA-256 is not published by ScienceBase; it is computed on first download,
# pinned from the first driver download (2026-12-16); override via env only for testing.
ZIP_SHA256="${ZIP_SHA256:-eed5fc264a1af6074783685de96b433b1d5ce4a1f8e09528449dbd4f9ba03204}"
UA="openzl-public-datasets-usgs-bbs/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Item metadata: identity, rights, file size and MD5.
item_json="$DOWNLOAD_DIR/item.json"
rm -f "$item_json.part"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 5 --retry-all-errors \
  --max-time 120 --max-filesize 5000000 \
  --user-agent "$UA" --header "Accept: application/json" \
  --output "$item_json.part" "$ITEM_URL"
mv "$item_json.part" "$item_json"

python3 -I - "$item_json" "$ITEM_ID" "$ZIP_NAME" "$ZIP_BYTES" "$ZIP_MD5" <<'PY'
import json, sys
path, item_id, name, size, md5 = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
d = json.load(open(path, encoding="utf-8"))
if d.get("id") != item_id:
    raise SystemExit(f"unexpected ScienceBase item id {d.get('id')!r}")
title = d.get("title") or ""
if "Breeding Bird Survey" not in title or "2026 Release" not in title:
    raise SystemExit(f"unexpected item title {title!r}")
rights = d.get("rights") or ""
if "CC0" not in rights and "publicdomain/zero" not in rights:
    raise SystemExit(f"rights no longer CC0: {rights!r}")
files = [f for f in d.get("files", []) if f.get("name") == name]
if len(files) != 1:
    raise SystemExit(f"expected one {name}, found {len(files)}")
f = files[0]
if int(f.get("size") or 0) != size:
    raise SystemExit(f"{name} size changed: {f.get('size')}")
ck = f.get("checksum") or {}
if str(ck.get("type", "")).upper() != "MD5" or str(ck.get("value", "")).lower() != md5:
    raise SystemExit(f"{name} checksum changed: {ck}")
print(f"metadata_validation=ok item={item_id} title={title!r} rights=CC0-1.0 size={size} md5={md5}")
PY

zip_path="$DOWNLOAD_DIR/$ZIP_NAME"

check_zip() {
  local p="$1"
  local actual
  actual="$(stat -c %s "$p")"
  if [ "$actual" != "$ZIP_BYTES" ]; then
    echo "size mismatch: $actual != $ZIP_BYTES"; return 1
  fi
  if [ "$(md5sum "$p" | cut -d' ' -f1)" != "$ZIP_MD5" ]; then
    echo "md5 mismatch"; return 1
  fi
  local sha
  sha="$(sha256sum "$p" | cut -d' ' -f1)"
  echo "zip_sha256=$sha"
  if [ -n "$ZIP_SHA256" ] && [ "$sha" != "$ZIP_SHA256" ]; then
    echo "sha256 mismatch: $sha != $ZIP_SHA256"; return 1
  fi
  return 0
}

if [ -s "$zip_path" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] && check_zip "$zip_path"; then
  echo "cache_hit $zip_path"
else
  rm -f "$zip_path"
  ok=0
  for attempt in 1 2 3 4 5; do
    rm -f "$zip_path.part"
    echo "[$(date -Is)] GET attempt=$attempt $ZIP_URL"
    if curl --fail --silent --show-error --location \
        --retry 5 --retry-delay 10 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --max-filesize "$((ZIP_BYTES + 1048576))" \
        --user-agent "$UA" --output "$zip_path.part" "$ZIP_URL" \
      && check_zip "$zip_path.part"; then
      mv "$zip_path.part" "$zip_path"
      ok=1
      break
    fi
    echo "attempt $attempt failed; retrying from scratch (server ignores Range)"
    sleep 15
  done
  rm -f "$zip_path.part"
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch a valid $ZIP_NAME" >&2; exit 1; }
fi

# 2. Semantic validation: exact CSV members, expected header, CRC-checked decode.
python3 -I - "$zip_path" <<'PY'
import sys, zipfile
want = [f"50-StopData/Fifty{i}.csv" for i in range(1, 11)]
header = ",".join(["RouteDataID", "CountryNum", "StateNum", "Route", "RPID", "Year", "AOU"]
                  + [f"Stop{i}" for i in range(1, 51)])
zf = zipfile.ZipFile(sys.argv[1])
csvs = sorted(zi.filename for zi in zf.infolist() if not zi.is_dir())
if sorted(want) != csvs:
    raise SystemExit(f"unexpected ZIP members: {csvs}")
total = 0
for name in want:
    zi = zf.getinfo(name)
    with zf.open(zi) as fb:   # zipfile raises BadZipFile on CRC mismatch at EOF
        first = fb.readline().decode("ascii").rstrip("\r\n")
        if first != header:
            raise SystemExit(f"{name}: unexpected header {first[:80]!r}")
        second = fb.readline().decode("ascii").rstrip("\r\n").split(",")
        if len(second) != 57 or not all(x.strip().lstrip("-").isdigit() for x in second):
            raise SystemExit(f"{name}: first data row is not 57 integers")
        while fb.read(8 << 20):
            pass
    total += zi.file_size
    print(f"member_ok {name} uncompressed={zi.file_size} crc={zi.CRC:08x}")
print(f"zip_validation=ok members={len(want)} uncompressed_total={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
