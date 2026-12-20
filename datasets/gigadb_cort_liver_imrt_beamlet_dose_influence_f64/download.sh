#!/usr/bin/env bash
# Download the CORT liver case archive (GigaDB 10.5524/100110) plus its CC0
# readme, then validate size, MD5, ZIP structure and every member CRC-32.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gigadb_cort_liver_imrt_beamlet_dose_influence_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://s3.ap-northeast-1.wasabisys.com/gigadb-datasets/live/pub/10.5524/100001_101000/100110"
ARCHIVE_NAME="LIVER.zip"
ARCHIVE_BYTES=559229273
# Wasabi object metadata x-amz-meta-md5chksum = a3EdNaDnhaABjVYrOxHZkA== (base64)
ARCHIVE_MD5="6b711d35a0e785a0018d562b3b11d990"
UA="openzl-public-datasets-cort-liver/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Small text resources: readme with the CC0 statement, and the case README.
for name in readme_100110.txt README; do
  dest="$DOWNLOAD_DIR/$name"
  if [ ! -s "$dest" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$dest.part"
    curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
      --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
      --output "$dest.part" "$BASE_URL/$name"
    mv "$dest.part" "$dest"
  fi
done
grep -q "10.5524/100110" "$DOWNLOAD_DIR/readme_100110.txt" || { echo "FATAL: readme does not identify DOI 10.5524/100110" >&2; exit 1; }
grep -q "CC0 1.0 Universal" "$DOWNLOAD_DIR/readme_100110.txt" || { echo "FATAL: readme no longer carries the CC0 1.0 statement" >&2; exit 1; }
grep -q "GantryG_CouchC_D.mat" "$DOWNLOAD_DIR/README" || { echo "FATAL: README does not describe GantryG_CouchC_D.mat" >&2; exit 1; }
echo "license_check=ok CC0-1.0 doi=10.5524/100110"

archive="$DOWNLOAD_DIR/$ARCHIVE_NAME"
if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$archive" "$archive.part"
fi
if [ -s "$archive" ] && [ "$(stat -c %s "$archive")" != "$ARCHIVE_BYTES" ]; then
  echo "discarding wrong-sized cached archive"
  rm -f "$archive"
fi
if [ ! -s "$archive" ]; then
  if [ -s "$archive.part" ] && [ "$(stat -c %s "$archive.part")" -gt "$ARCHIVE_BYTES" ]; then
    rm -f "$archive.part"
  fi
  if [ ! -s "$archive.part" ] || [ "$(stat -c %s "$archive.part")" != "$ARCHIVE_BYTES" ]; then
    # Liveness check with a one-byte range GET.
    curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
      --user-agent "$UA" --output /dev/null "$BASE_URL/$ARCHIVE_NAME"
    curl --fail --location --show-error --silent -C - \
      --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$archive.part" "$BASE_URL/$ARCHIVE_NAME"
  fi
  got="$(stat -c %s "$archive.part")"
  if [ "$got" != "$ARCHIVE_BYTES" ]; then
    echo "FATAL: $ARCHIVE_NAME has $got bytes, expected $ARCHIVE_BYTES (re-run to resume)" >&2
    exit 1
  fi
  mv "$archive.part" "$archive"
fi

actual_md5="$(md5sum "$archive" | cut -d' ' -f1)"
echo "archive_bytes=$(stat -c %s "$archive") md5=$actual_md5 sha256=$(sha256sum "$archive" | cut -d' ' -f1)"
if [ "$actual_md5" != "$ARCHIVE_MD5" ]; then
  echo "FATAL: $ARCHIVE_NAME MD5 $actual_md5 != published $ARCHIVE_MD5" >&2
  exit 1
fi

# Semantic validation: ZIP central directory, member set, all CRC-32s, and a
# MAT v5 header on every dose-influence member.
python3 -I - "$archive" <<'PY'
import re
import sys
import zipfile

path = sys.argv[1]
pat = re.compile(r"^Gantry(-?\d+)_Couch(-?\d+)_D\.mat$")
with zipfile.ZipFile(path) as zf:
    infos = zf.infolist()
    if len(infos) != 140:
        raise SystemExit(f"FATAL: {len(infos)} ZIP entries, expected 140")
    d = [i for i in infos if pat.match(i.filename)]
    beaminfo = {i.filename for i in infos if i.filename.endswith("_BEAMINFO.mat")}
    if len(d) != 56:
        raise SystemExit(f"FATAL: {len(d)} *_D.mat members, expected 56")
    total = sum(i.file_size for i in d)
    if total != 601219875:
        raise SystemExit(f"FATAL: *_D.mat uncompressed total {total}, expected 601219875")
    for i in d:
        if i.filename.replace("_D.mat", "_BEAMINFO.mat") not in beaminfo:
            raise SystemExit(f"FATAL: no BEAMINFO for {i.filename}")
        with zf.open(i) as fh:
            if not fh.read(116).startswith(b"MATLAB 5.0 MAT-file"):
                raise SystemExit(f"FATAL: {i.filename} lacks a MAT v5 header")
    if "GantryCouchAngles.mat" not in {i.filename for i in infos}:
        raise SystemExit("FATAL: GantryCouchAngles.mat missing")
    bad = zf.testzip()
    if bad is not None:
        raise SystemExit(f"FATAL: CRC-32 failure in member {bad}")
print(f"zip_validation=ok entries=140 d_members=56 d_uncompressed={total} crc=all_ok")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
