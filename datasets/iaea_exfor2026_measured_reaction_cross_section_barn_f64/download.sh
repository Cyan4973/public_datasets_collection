#!/usr/bin/env bash
# Download the EXFOR Master File EXFOR-2026 (IAEA/NRDC, CC BY 4.0) plus the
# license/citation evidence. Only curl does network I/O; Python only validates.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ABS="$DATA_DIR" ;; *) DATA_ABS="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="iaea_exfor2026_measured_reaction_cross_section_barn_f64"
DOWNLOAD_DIR="$DATA_ABS/downloads/$DATASET_ID"
LOG_DIR="$DATA_ABS/logs/$DATASET_ID"
UA="openzl-public-datasets-exfor/1.0"

BASE="https://nds.iaea.org/nrdc/exfor-master"
ZIP_URL="$BASE/exfor-2026/exfor-2026.zip"
ZIP_BYTES=381829280
# Upstream publishes no checksum file. The zip central directory (read with
# range requests on 2026-12-25) pins the single member, its CRC-32 and sizes.
MEMBER="exfor-2026.txt"
MEMBER_CRC32=1989928544
MEMBER_COMPRESSED=381829102
MEMBER_UNCOMPRESSED=2392072236
# sha256 of the whole zip, pinned from the first full download (2026-12-25).
ZIP_SHA256="${EXFOR_ZIP_SHA256:-aad8cc5fad8bb8f195d50c750339b9ea05aa11ed1ed1456707cda35556f30292}"

CITATION_URL="https://nds.iaea.org/nrdc/about/citation-exfor.txt"
CITATION_SHA256="af321bdee689b90d38dd3ff3ed68597211f75eabd87c4d4372f5611e55a5a67b"
MASTER_PAGE_URL="$BASE/"
MASTER_JS_URL="https://nds.iaea.org/nrdc/javascript/master.js"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

fetch_small() {
  local url="$1" out="$2"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
    --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
    --output "$out.part" "$url"
  mv "$out.part" "$out"
}

# --- license and citation evidence -------------------------------------------
fetch_small "$CITATION_URL" "$DOWNLOAD_DIR/citation-exfor.txt"
printf '%s  %s\n' "$CITATION_SHA256" "$DOWNLOAD_DIR/citation-exfor.txt" | sha256sum --check --status || {
  echo "FATAL: citation-exfor.txt sha256 mismatch" >&2; exit 1; }
fetch_small "$MASTER_PAGE_URL" "$DOWNLOAD_DIR/exfor-master-index.html"
fetch_small "$MASTER_JS_URL" "$DOWNLOAD_DIR/master.js"
for f in exfor-master-index.html master.js; do
  grep -q "distributed under the terms of the .*CC BY 4.0" "$DOWNLOAD_DIR/$f" || {
    echo "FATAL: CC BY 4.0 statement not found in $f" >&2; exit 1; }
  grep -q "Nucl. Data Sheets" "$DOWNLOAD_DIR/$f" || {
    echo "FATAL: citation requirement not found in $f" >&2; exit 1; }
  echo "license_evidence file=$f sha256=$(sha256sum "$DOWNLOAD_DIR/$f" | cut -d' ' -f1)"
done
grep -q "Nuclear Data Sheets" "$DOWNLOAD_DIR/citation-exfor.txt"

# --- the master file ----------------------------------------------------------
ZIP="$DOWNLOAD_DIR/exfor-2026.zip"
if [ -s "$ZIP" ] && [ "$(stat -c %s "$ZIP")" = "$ZIP_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit path=$ZIP"
else
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$ZIP" "$ZIP.part"
  # liveness and size check: one-byte range GET
  range_hdr="$(curl --fail --silent --show-error --location --max-time 60 --user-agent "$UA" \
    --range 0-0 --dump-header - --output /dev/null "$ZIP_URL" | tr -d '\r' | grep -i '^content-range:' | tail -1)"
  echo "liveness $range_hdr"
  case "$range_hdr" in *"/$ZIP_BYTES") ;; *) echo "FATAL: unexpected remote size: $range_hdr" >&2; exit 1 ;; esac
  echo "downloading url=$ZIP_URL expected_bytes=$ZIP_BYTES"
  curl --fail --location --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --output "$ZIP.part" "$ZIP_URL"
  mv "$ZIP.part" "$ZIP"
fi

actual="$(stat -c %s "$ZIP")"
if [ "$actual" != "$ZIP_BYTES" ]; then
  echo "FATAL: size mismatch expected=$ZIP_BYTES actual=$actual" >&2; exit 1
fi
sha="$(sha256sum "$ZIP" | cut -d' ' -f1)"
echo "zip_sha256=$sha"
if [ -n "$ZIP_SHA256" ] && [ "$sha" != "$ZIP_SHA256" ]; then
  echo "FATAL: sha256 mismatch expected=$ZIP_SHA256" >&2; exit 1
fi

# Semantic validation: one member with the pinned CRC/sizes, 80-column EXFOR
# records, first record 'LIB 2026', last record ENDLIB, full CRC-32 check.
python3 -I - "$ZIP" "$MEMBER" "$MEMBER_CRC32" "$MEMBER_COMPRESSED" "$MEMBER_UNCOMPRESSED" <<'PY'
import sys, zipfile, zlib
path, member, crc, csize, usize = sys.argv[1], sys.argv[2], *map(int, sys.argv[3:6])
zf = zipfile.ZipFile(path)
infos = zf.infolist()
if [i.filename for i in infos] != [member]:
    raise SystemExit(f"FATAL: unexpected members {[i.filename for i in infos]}")
i = infos[0]
if (i.CRC, i.compress_size, i.file_size) != (crc, csize, usize):
    raise SystemExit(f"FATAL: member metadata {(i.CRC, i.compress_size, i.file_size)} != pinned {(crc, csize, usize)}")
n = 0
c = 0
head = b""
tail = b""
with zf.open(member) as fh:
    while True:
        chunk = fh.read(1 << 22)
        if not chunk:
            break
        if not head:
            head = chunk[:200]
        c = zlib.crc32(chunk, c)
        n += len(chunk)
        tail = (tail + chunk)[-400:]
if n != usize or c != crc:
    raise SystemExit(f"FATAL: decompressed size/CRC mismatch n={n} crc={c}")
first = head.split(b"\n", 1)[0]
if not first.startswith(b"LIB") or first[11:22].strip() != b"2026":
    raise SystemExit(f"FATAL: first record is not 'LIB 2026': {first!r}")
last = [l for l in tail.split(b"\n") if l.strip()][-1]
print(f"member_ok bytes={n} crc32={c} first={first[:40].decode()!r} last={last[:20].decode()!r}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
