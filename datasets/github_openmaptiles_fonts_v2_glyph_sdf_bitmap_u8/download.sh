#!/usr/bin/env bash
# Fetch the OpenMapTiles fonts v2.0 release ZIP (glyph PBFs) plus the
# repository README, generator and per-family licence files at the v2.0 tag.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_openmaptiles_fonts_v2_glyph_sdf_bitmap_u8"
TAG_COMMIT="a4f9e7cf18aa382945c0a912f3022ba94a0b1d52"
ZIP_URL="https://github.com/openmaptiles/fonts/releases/download/v2.0/v2.0.zip"
RAW_BASE="https://raw.githubusercontent.com/openmaptiles/fonts/$TAG_COMMIT"
EXPECTED_ZIP_BYTES=73756700
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-collection/1.0 (openmaptiles fonts glyph sdf)"

mkdir -p "$DL_DIR/docs" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Small repository documents at the v2.0 tag commit (checked by git blob SHA-1
#    and licence sentences in scripts/common.py).
DOCS=(
  "README.md"
  "generate.js"
  "package.json"
  "noto-sans/fonts.json"
  "noto-sans/LICENSE"
  "metropolis/SIL Open Font License.txt"
  "open-sans/LICENSE.txt"
  "open-sans/Apache License.txt"
  "pt-sans/OFL.txt"
  "roboto/LICENSE.txt"
  "roboto/COPYRIGHT.txt"
)
for rel in "${DOCS[@]}"; do
  out="$DL_DIR/docs/$rel"
  mkdir -p "$(dirname "$out")"
  if [ ! -s "$out" ]; then
    curl -fsSL --retry 5 --retry-delay 2 --retry-all-errors --max-time 120 \
      --max-filesize 100000 -A "$UA" -o "$out.part" "$RAW_BASE/${rel// /%20}"
    mv "$out.part" "$out"
  fi
  echo "doc $rel bytes=$(wc -c < "$out")"
done

# 2. Release ZIP (73,756,700 bytes; GitHub redirects to a signed asset URL).
zip="$DL_DIR/v2.0.zip"
if [ -s "$zip" ] && [ "$(wc -c < "$zip")" = "$EXPECTED_ZIP_BYTES" ]; then
  echo "cache_hit $zip"
else
  rm -f "$zip"
  part="$zip.part"
  if [ -f "$part" ] && [ "$(wc -c < "$part")" -gt "$EXPECTED_ZIP_BYTES" ]; then
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(wc -c < "$part")" != "$EXPECTED_ZIP_BYTES" ]; then
    curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -A "$UA" -o "$part" "$ZIP_URL"
  fi
  got="$(wc -c < "$part")"
  if [ "$got" != "$EXPECTED_ZIP_BYTES" ]; then
    echo "FATAL: zip size $got != $EXPECTED_ZIP_BYTES" >&2
    exit 1
  fi
  mv "$part" "$zip"
fi

# 3. Semantic validation: documents, central-directory hash, full SHA-256 pin
#    (once known), member layout (57 fontstacks x 256 range PBFs) and every
#    member's CRC-32.
python3 -I - "$RECIPE_DIR/scripts" "$DL_DIR" <<'PY'
import hashlib, sys, zipfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import common as C
dl = Path(sys.argv[2])
C.check_docs(dl / "docs")
print("docs_ok blobs_and_licence_sentences")
rows = C.load_fontstacks(Path(sys.argv[1]) / "fontstacks.tsv")
zp = dl / C.ZIP_NAME
data = zp.read_bytes()
if len(data) != C.ZIP_BYTES:
    raise SystemExit("zip size mismatch")
if hashlib.sha256(data[C.ZIP_CD_OFFSET:]).hexdigest() != C.ZIP_CD_SHA256:
    raise SystemExit("zip central directory SHA-256 mismatch")
full = hashlib.sha256(data).hexdigest()
print(f"zip_sha256={full}")
if C.ZIP_SHA256 and full != C.ZIP_SHA256:
    raise SystemExit("zip SHA-256 mismatch")
names = [r["fontstack"] for r in rows]
with zipfile.ZipFile(zp) as zf:
    got = {i.filename for i in zf.infolist()}
    want = {f"{n}/" for n in names} | {f"{n}/{r}" for n in names for r in C.RANGE_FILES}
    if got != want:
        raise SystemExit(f"zip layout mismatch: missing={sorted(want - got)[:5]} extra={sorted(got - want)[:5]}")
    bad = zf.testzip()
    if bad is not None:
        raise SystemExit(f"CRC failure in member {bad}")
    sample = zf.read("Open Sans Regular/0-255.pbf")
    if not sample.startswith(b"\x0a") or b"Open Sans Regular" not in sample[:64]:
        raise SystemExit("Open Sans Regular/0-255.pbf does not look like a glyph PBF")
print(f"zip_ok entries={len(got)} fontstacks={len(names)} crc=all_ok")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
