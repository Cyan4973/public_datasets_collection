#!/usr/bin/env bash
# Fetch the pinned Freedoom v0.13.0 release zip (freedoom2.wad inside) and the
# tag's COPYING.adoc. Network I/O is curl only; Python only validates.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="freedoom_v0130_wad_palette_index_textures_u8"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

ZIP_URL="https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip"
ZIP_PATH="$DL_DIR/freedoom-0.13.0.zip"
ZIP_SIZE=24143781
ZIP_SHA256="3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59"
LIC_URL="https://raw.githubusercontent.com/freedoom/freedoom/cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae/COPYING.adoc"
LIC_PATH="$DL_DIR/COPYING.adoc"
LIC_BLOB="57a9f63e95a8f66ac4edc7aa9d446f4297176355"
UA="openzl-public-datasets-freedoom-wad/1.0"

if [[ -s "$ZIP_PATH" && "$(stat -c %s "$ZIP_PATH")" == "$ZIP_SIZE" ]]; then
  echo "cache_hit $ZIP_PATH"
else
  if [[ -s "$ZIP_PATH" ]]; then mv "$ZIP_PATH" "$ZIP_PATH.part"; fi
  curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    -o "$ZIP_PATH.part" "$ZIP_URL"
  got="$(stat -c %s "$ZIP_PATH.part")"
  if [[ "$got" != "$ZIP_SIZE" ]]; then
    echo "zip size mismatch: expected $ZIP_SIZE got $got" >&2
    rm -f "$ZIP_PATH.part"
    exit 1
  fi
  mv "$ZIP_PATH.part" "$ZIP_PATH"
fi

if [[ ! -s "$LIC_PATH" ]]; then
  curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --user-agent "$UA" \
    -o "$LIC_PATH.part" "$LIC_URL"
  mv "$LIC_PATH.part" "$LIC_PATH"
fi
lic_blob="$( { printf 'blob %s\0' "$(stat -c %s "$LIC_PATH")"; cat "$LIC_PATH"; } | sha1sum | awk '{print $1}')"
if [[ "$lic_blob" != "$LIC_BLOB" ]]; then
  echo "COPYING.adoc git blob mismatch: $lic_blob" >&2
  rm -f "$LIC_PATH"
  exit 1
fi
grep -q "Redistribution and use in source and binary forms" "$LIC_PATH"

zip_sha="$(sha256sum "$ZIP_PATH" | awk '{print $1}')"
echo "zip_sha256=$zip_sha"
echo "$zip_sha  freedoom-0.13.0.zip" > "$DL_DIR/zip.sha256"
if [[ -n "$ZIP_SHA256" && "$zip_sha" != "$ZIP_SHA256" ]]; then
  echo "zip sha256 mismatch" >&2
  exit 1
fi

# Semantic validation: the zip central directory must list freedoom2.wad with
# the pinned size/CRC-32; the member must inflate with a correct CRC-32 and
# start with the IWAD magic and a sane lump directory containing the
# texture-graphics markers.
python3 -I - "$ZIP_PATH" <<'PY'
import hashlib, struct, sys, zipfile
zp = sys.argv[1]
member = "freedoom-0.13.0/freedoom2.wad"
with zipfile.ZipFile(zp) as z:
    info = z.getinfo(member)
    if info.file_size != 28787748 or info.CRC != 0x68A76EB5:
        sys.exit(f"member size/CRC mismatch: {info.file_size} {info.CRC:#x}")
    data = z.read(member)
if data[:4] != b"IWAD":
    sys.exit("freedoom2.wad lacks IWAD magic")
n, off = struct.unpack_from("<ii", data, 4)
if not (0 < n < 100000 and off + 16 * n <= len(data)):
    sys.exit("bad WAD directory")
names = {data[off + 16 * i + 8: off + 16 * i + 16].split(b"\0")[0] for i in range(n)}
for need in (b"PLAYPAL", b"COLORMAP", b"TEXTURE1", b"PNAMES", b"P_START", b"P_END", b"F_START", b"F_END"):
    if need not in names:
        sys.exit(f"WAD directory lacks {need!r}")
print(f"freedoom2.wad ok: {len(data)} bytes, {n} lumps, sha256={hashlib.sha256(data).hexdigest()}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL_DIR" | awk '{print $1}')"
