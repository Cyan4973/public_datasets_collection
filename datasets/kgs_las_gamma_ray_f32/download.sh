#!/usr/bin/env bash
# Fetch the complete flat Kansas Geological Survey yearly LAS archives
# (logs received in 2021-2025) and the KGS Terms of Use page, then validate
# them semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="kgs_las_gamma_ray_f32"
BASE_URL="${KGS_LAS_BASE_URL:-https://www.kgs.ku.edu/PRS/Scans/Log_Summary}"
TERMS_URL="${KGS_TERMS_URL:-https://www.kgs.ku.edu/General/copyright.html}"
# One line per complete, flat yearly archive (logs received in that year):
#   year size members cd_offset cd_tail_sha256 whole_file_sha256|- non_las_allowlist|-
# cd_tail_sha256 is the SHA-256 of the bytes from the central-directory offset
# to EOF (central directory plus end record), read by range request before the
# first download; it pins every member name, compressed size, uncompressed
# size and CRC-32, and the CRC-32 of every member is then checked by a full
# decompression test below. The whole-file SHA-256 of every archive is pinned
# too (2024 recorded from its first complete download, the other years from the
# 2026-11-30 multi-year download whose CD-tail and CRC checks passed). Not used: 2026.zip (partial, still growing), the nested pre-2021
# archives and ks_las_files.zip.
# Source quirk: some members carry a .las name but are not LAS text (CRC-valid
# as published): KGS "lib.blobber3.download():" 86-byte error stubs, HTML
# error pages, PDFs, an all-zero file, a macOS AppleDouble file, a quoted-CSV
# export and a binary blob. They are tolerated here by exact name (found with
# scripts/probe_archives.py: no ~V in the first 4 KiB) and rejected by
# build.sh/verify.sh; any other member lacking a ~V section is fatal.
ARCHIVES="
2021 339071464 592 339021714 4ef92966e31772b8eb99bfca2b9ee8e78deb8d12e2433e8edad3f0d0d35da330 d1714ded51c65cd68847fdbc137ed8bd44390df94e093f340600402f8108a5e9 1051725863.las,1051725957.las,1052060599.las,1052060601.las,1052060603.las
2022 151953616 264 151931418 cbb6e87de2e89557fb37f82b73f272f030e53d9a383b68cb3fe435b3888c6ae9 251b2732ceb32be4845a13232000712b6fc7476cc0ff3e992ae061ab63809eea 1052700553.las
2023 339959999 708 339900505 ac15c7ed433741139c60ca25d11db998e623b041ec4f3b909eb36ac60bdfcea2 b258796f6646f758824daeb486db1d3b56750293c64f152a964eb3b5d2d1edb6 1053292672.las,1053375814.las,1053375818.las,1053375831.las,1053375841.las,1053375844.las,1053375848.las,1053375853.las,1053375854.las,1053375858.las,1053375859.las,1053375860.las,1053379583.las,1053379584.las,1053379585.las,1053428763.las,1053428770.las,1053428775.las,1053428810.las,1053428816.las,1053428820.las,1053428828.las
2024 852819087 3810 852499025 bbd869d7a985417a23b416d5229a79175b2dc3333749a693a4d9cad14cbb80f4 5b85331e0fbf3ce8621cee95a08eeb9f3df93527de0eb37949a234015efaf4b2 1054310828.las,1055044140.las
2025 638335984 2715 638107902 e17f0a4da2ace08256ba0d0baa835a1c9631981347804d83fb46875ad705bcc2 c5685b06e928c95f989038318cee96ffe6e8f68c0fff76ddf8794b00f63e6d2a 1055936304.las,1057019407.las
"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-kgs-las/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Terms of Use page (small); must still carry the reuse grant and citation.
terms="$DOWNLOAD_DIR/copyright.html"
curl --fail --silent --show-error --location \
  --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 1000000 \
  --user-agent "$UA" --output "$terms.part" "$TERMS_URL"
mv "$terms.part" "$terms"
python3 -I - "$terms" <<'PY'
import re
import sys

text = open(sys.argv[1], "rb").read().decode("latin-1")
flat = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", text))
needles = (
    "The user is granted the right, without any fee or cost, to access, link to and use, publish, distribute, disseminate, transfer, or in any manner alter, modify, revise, copy, edit, or digitize this information.",
    "The source of this material is the Kansas Geological Survey website at http://www.kgs.ku.edu/.",
)
for needle in needles:
    if needle not in flat:
        raise SystemExit(f"FATAL: KGS Terms of Use page no longer contains: {needle!r}")
print("terms_of_use_grant=ok")
PY

# 2. The yearly LAS archives (resumable, stall-bounded; one .part per archive).
validate_archive() {
  python3 -I - "$@" <<'PY'
import hashlib
import sys
import zipfile
import zlib

path, cd_offset, cd_sha, expected_members = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
known_non_las = set() if sys.argv[5] == "-" else set(sys.argv[5].split(","))
non_las = []
with open(path, "rb") as fh:
    fh.seek(cd_offset)
    tail = fh.read()
if hashlib.sha256(tail).hexdigest() != cd_sha:
    raise SystemExit(f"FATAL: {path}: ZIP central directory SHA-256 differs from the pinned value")
with zipfile.ZipFile(path) as zf:
    infos = zf.infolist()
    if len(infos) != expected_members:
        raise SystemExit(f"FATAL: {path}: {len(infos)} members, expected {expected_members}")
    total = 0
    for info in infos:
        if not info.filename.lower().endswith(".las") or "/" in info.filename:
            raise SystemExit(f"FATAL: {path}: unexpected member {info.filename!r}")
        crc = 0
        with zf.open(info) as member:
            head = member.read(4096)
            if b"~V" not in head.upper():
                non_las.append(info.filename)
                if info.filename not in known_non_las:
                    raise SystemExit(f"FATAL: {path}: member {info.filename} lacks a LAS ~V section in its first 4 KiB")
            crc = zlib.crc32(head, crc)
            size = len(head)
            while True:
                chunk = member.read(1 << 20)
                if not chunk:
                    break
                crc = zlib.crc32(chunk, crc)
                size += len(chunk)
        if crc != info.CRC or size != info.file_size:
            raise SystemExit(f"FATAL: {path}: CRC/size mismatch in member {info.filename}")
        total += size
if set(non_las) != known_non_las:
    raise SystemExit(f"FATAL: {path}: non-LAS member set {sorted(non_las)} != pinned {sorted(known_non_las)}")
print(f"known_non_las_members={','.join(sorted(non_las)) or '-'} (rejected by build)")
print(f"archive_validation=ok path={path} members={len(infos)} uncompressed_bytes={total} cd_sha256={cd_sha}")
PY
}

while read -r -u 3 year size members cd_offset cd_sha whole_sha non_las; do
  [ -n "$year" ] || continue
  url="$BASE_URL/$year.zip"
  archive="$DOWNLOAD_DIR/$year.zip"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
    rm -f "$archive" "$archive.part"
  fi
  if [ -s "$archive" ]; then
    echo "cache_hit path=$archive"
  else
    echo "liveness check url=$url"
    curl --fail --silent --show-error --location --max-time 60 \
      --range 0-0 --user-agent "$UA" --output /dev/null "$url"
    echo "downloading url=$url expected_bytes=$size"
    curl --fail --location --continue-at - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$archive.part" "$url"
    part_bytes="$(wc -c < "$archive.part" | tr -d ' ')"
    if [ "$part_bytes" != "$size" ]; then
      echo "FATAL: partial archive $archive.part has $part_bytes bytes, expected $size; rerun to resume" >&2
      exit 1
    fi
    mv "$archive.part" "$archive"
  fi
  actual_bytes="$(wc -c < "$archive" | tr -d ' ')"
  if [ "$actual_bytes" != "$size" ]; then
    echo "FATAL: $archive size mismatch: expected=$size actual=$actual_bytes" >&2
    exit 1
  fi
  validate_archive "$archive" "$cd_offset" "$cd_sha" "$members" "$non_las"
  sha="$(sha256sum "$archive" | cut -d' ' -f1)"
  if [ "$whole_sha" != "-" ]; then
    if [ "$sha" != "$whole_sha" ]; then
      echo "FATAL: $archive SHA-256 mismatch: expected=$whole_sha actual=$sha" >&2
      exit 1
    fi
    echo "archive_sha256 year=$year sha256=$sha (matches pin)"
  else
    echo "archive_sha256 year=$year sha256=$sha (logged; content pinned by size, CD-tail SHA-256 and member CRC-32s)"
  fi
done 3<<< "$ARCHIVES"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
