#!/usr/bin/env bash
# Download the 33 pinned KHGX Archive-II V06 volumes (2024-07-08, Hurricane
# Beryl, VCP 212) from the anonymous unidata-nexrad-level2 bucket.
# Every file is checked for exact size, its S3 multipart ETag (recomputed
# locally from 8 MiB part MD5s), the AR2V0006/KHGX volume header, and a first
# LDM metadata record that bzip2-decodes and reports VCP 212.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="unidata_nexrad_level2_khgx_beryl_zdr_u16"
BASE_URL="https://unidata-nexrad-level2.s3.amazonaws.com"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
VOLUMES="$RECIPE_DIR/volumes.tsv"
UA="openzl-public-datasets-nexrad-zdr/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

validate() {
  python3 -I - "$1" "$2" "$3" <<'PY'
import bz2
import hashlib
import struct
import sys

path, size, etag = sys.argv[1], int(sys.argv[2]), sys.argv[3]
part = 8 * 1024 * 1024
digests = []
total = 0
with open(path, "rb") as fh:
    head = fh.read(24)
    fh.seek(0)
    while block := fh.read(part):
        digests.append(hashlib.md5(block).digest())
        total += len(block)
if total != size:
    raise SystemExit(f"{path}: size {total} != pinned {size}")
local = hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"
if local != etag:
    raise SystemExit(f"{path}: multipart ETag {local} != pinned {etag}")
if not head.startswith(b"AR2V0006.") or head[20:24] != b"KHGX":
    raise SystemExit(f"{path}: not an AR2V0006 KHGX volume header: {head!r}")
with open(path, "rb") as fh:
    fh.seek(24)
    (n,) = struct.unpack(">i", fh.read(4))
    record = bz2.decompress(fh.read(abs(n)))
vcp = None
pos = 0
while pos + 28 <= len(record):
    if record[pos + 15] == 5:
        vcp = struct.unpack_from(">H", record, pos + 28 + 4)[0]
    pos += 2432
if vcp != 212:
    raise SystemExit(f"{path}: metadata record reports VCP {vcp}, expected 212")
print(f"ok {path.rsplit('/', 1)[-1]} bytes={total} etag={local} vcp={vcp}")
PY
}

count=0
total=0
while IFS=$'\t' read -r key size etag; do
  case "$key" in ''|'#'*) continue ;; esac
  name="${key##*/}"
  dest="$DOWNLOAD_DIR/$name"
  if [ -f "$dest" ] && validate "$dest" "$size" "$etag"; then
    :
  else
    rm -f "$dest"
    if [ -f "$dest.part" ] && [ "$(stat -c %s "$dest.part")" -gt "$size" ]; then
      rm -f "$dest.part"
    fi
    echo "fetch $key ($size bytes)"
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      -o "$dest.part" "$BASE_URL/$key"
    if ! validate "$dest.part" "$size" "$etag"; then
      rm -f "$dest.part"
      echo "FATAL: validation failed for $key" >&2
      exit 1
    fi
    mv "$dest.part" "$dest"
  fi
  count=$((count + 1))
  total=$((total + size))
done < "$VOLUMES"

if [ "$count" -ne 33 ]; then
  echo "FATAL: expected 33 pinned volumes, got $count" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID volumes=$count bytes=$total"
