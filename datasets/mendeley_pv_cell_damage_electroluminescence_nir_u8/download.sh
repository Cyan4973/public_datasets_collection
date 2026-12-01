#!/usr/bin/env bash
# Download the 84 pinned near-IR electroluminescence PNGs (images/EL) of
# Mendeley Data pxyzzkbs4b version 1 (PV_EL_HDR_BW_Test_DB, CC BY 4.0) plus the
# small documentation/metadata files. BW (NIR reflectance) and HDR (visible)
# images are a different modality and are NOT downloaded.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mendeley_pv_cell_damage_electroluminescence_nir_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
EL_DIR="$DOWNLOAD_DIR/images/EL"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINS="$RECIPE_DIR/scripts/el_pins.tsv"
MENDELEY_ID="pxyzzkbs4b"
VERSION=1
EL_FOLDER_ID="0e5a3547-e5fd-47ba-85f7-397b5880ee7d"
API="https://data.mendeley.com/public-api/datasets/$MENDELEY_ID"
FILES_BASE="https://data.mendeley.com/public-files/datasets/$MENDELEY_ID/files"
UA="openzl-public-datasets-pvel/1.0"
export PYTHONDONTWRITEBYTECODE=1

# Documentation / auxiliary files: local name|file id|bytes|sha256 (from the
# version-1 dataset JSON, 2026-11-30). Not sample sources except FILE_INFO.CSV,
# which build/verify use only to cross-check EL dimensions and bit depth.
DOCS=(
  "FILE_INFO.CSV|a7f73ed7-6a92-4892-86ec-cb5c92ed5e15|12907|3b42cbb41b562b7ad572dfaec10672978a493c81c07bb96cde3cabcfd561abd6"
  "LICENSE.txt|88a65ed8-2485-4be7-a97e-1a20808d2c65|1744|8e81254485b5b9d650f2a314b4ad63f7c02701056da9b1fba7d243fcc3de9a97"
  "README.txt|d7f0f13d-a343-43c6-87f6-792fe5243732|6390|59d2795c363e6e2579b9efb746e6d090d7028e1a93fae857e6c12e29b7ee3ea0"
  "CITATION.txt|b79498d9-7274-4f90-9905-df8f0088fe38|1300|77d51387d6893e5c1e3d0fdf037acec2f21537549e20d0ebf28459503a996e33"
  "NAMING_CONVENCTIONS.txt|6a207baf-4b67-4a60-b67a-2beaae1f426b|7809|58742dc16c45293af22b4c9f8a8b0ed32fadf7516de8ba068a16382da2a4d4ec"
  "EXPERIMENTAL_PARAMETERS.txt|3f687d7d-f444-465b-a943-72ba9b87a544|3644|0d6502eb2d23250fca5271244e2d4ab91e3d8991a52d2d0e595bc73651e38576"
)

mkdir -p "$EL_DIR" "$LOG_DIR"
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
sha256_of() { sha256sum "$1" | awk '{print $1}'; }
size_of() { stat -L -c %s "$1"; }

# 1. Dataset metadata (version 1): identity, version and licence.
small_get "$API?version=$VERSION" "$DOWNLOAD_DIR/dataset_v$VERSION.json"
# 2. EL folder listing (version 1): exact file ids, sizes and sha256.
small_get "$API/files?folder_id=$EL_FOLDER_ID&version=$VERSION" "$DOWNLOAD_DIR/el_folder_v$VERSION.json"

python3 -I - "$DOWNLOAD_DIR/dataset_v$VERSION.json" "$DOWNLOAD_DIR/el_folder_v$VERSION.json" "$PINS" "$EL_FOLDER_ID" <<'PY'
import json
import sys

meta_path, folder_path, pins_path, folder_id = sys.argv[1:5]
meta = json.load(open(meta_path, encoding="utf-8"))
if meta.get("id") != "pxyzzkbs4b" or int(meta.get("version", -1)) != 1:
    raise SystemExit(f"FATAL: unexpected dataset id/version {meta.get('id')!r}/{meta.get('version')!r}")
if meta.get("name") != "PV_EL_HDR_BW_Test_DB":
    raise SystemExit(f"FATAL: dataset name changed: {meta.get('name')!r}")
if (meta.get("doi") or {}).get("id") != "10.17632/pxyzzkbs4b.1":
    raise SystemExit(f"FATAL: DOI changed: {meta.get('doi')!r}")
lic = meta.get("data_licence") or {}
if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in str(lic.get("url", "")):
    raise SystemExit(f"FATAL: licence is {lic.get('short_name')!r} {lic.get('url')!r}, expected CC BY 4.0")
listing = json.load(open(folder_path, encoding="utf-8"))
if not isinstance(listing, list):
    raise SystemExit("FATAL: EL folder listing is not a JSON list")
api = {}
for entry in listing:
    details = entry.get("content_details") or {}
    if entry.get("folder_id") != folder_id or entry.get("status") != "COMPLETED":
        raise SystemExit(f"FATAL: unexpected listing entry {entry.get('filename')!r}")
    api[entry["filename"]] = (entry["id"], int(entry["size"]), details.get("sha256_hash"), details.get("content_type"))
pins = {}
for line in open(pins_path, encoding="utf-8"):
    if line.startswith("#") or line.startswith("filename\t") or not line.strip():
        continue
    name, file_id, size, sha, *_ = line.rstrip("\n").split("\t")
    pins[name] = (file_id, int(size), sha, "image/png")
if api != pins:
    missing = sorted(set(pins) - set(api)); extra = sorted(set(api) - set(pins))
    changed = sorted(n for n in set(api) & set(pins) if api[n] != pins[n])
    raise SystemExit(f"FATAL: EL listing differs from pins: missing={missing} extra={extra} changed={changed}")
print(f"metadata_validation=ok dataset=pxyzzkbs4b version=1 licence='CC BY 4.0' el_files={len(pins)} bytes={sum(p[1] for p in pins.values())}")
PY

# 3. Small documentation / metadata files.
for spec in "${DOCS[@]}"; do
  IFS='|' read -r name file_id bytes sha <<<"$spec"
  dest="$DOWNLOAD_DIR/$name"
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$bytes" ] && [ "$(sha256_of "$dest")" = "$sha" ]; then
    echo "cache_hit file=$name"
    continue
  fi
  small_get "$FILES_BASE/$file_id/file_downloaded" "$dest"
  if [ "$(size_of "$dest")" != "$bytes" ] || [ "$(sha256_of "$dest")" != "$sha" ]; then
    echo "FATAL: $name size/sha256 mismatch" >&2
    rm -f "$dest"
    exit 1
  fi
  echo "downloaded file=$name bytes=$bytes"
done
head -1 "$DOWNLOAD_DIR/FILE_INFO.CSV" | grep -q 'File_Name;Image_Type;File_Type;' \
  || { echo "FATAL: FILE_INFO.CSV header unexpected" >&2; exit 1; }

# Semantic check of a PNG: signature, IHDR first, pinned width/height, bit
# depth 8, pinned colour type (0 gray or 6 RGBA), no interlace, ends with IEND.
check_png() {  # path width height color_type
  python3 -I - "$@" <<'PY'
import struct
import sys

path, width, height, ctype = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
with open(path, "rb") as handle:
    head = handle.read(33)
    handle.seek(-12, 2)
    tail = handle.read(12)
if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
    raise SystemExit(f"FATAL: {path} is not a PNG with leading IHDR")
w, h, bd, ct, cm, fm, il = struct.unpack(">IIBBBBB", head[16:29])
if (w, h, bd, ct, cm, fm, il) != (width, height, 8, ctype, 0, 0, 0):
    raise SystemExit(f"FATAL: {path} IHDR {w}x{h} bd={bd} ct={ct} il={il} differs from pin {width}x{height} ct={ctype}")
if tail[4:8] != b"IEND":
    raise SystemExit(f"FATAL: {path} does not end with IEND")
PY
}

# 4. The 84 EL images (resumable; URLs redirect to signed storage).
count=0
while IFS=$'\t' read -r -u 3 name file_id bytes sha width height ctype; do
  case "$name" in ''|'#'*|filename) continue ;; esac
  dest="$EL_DIR/$name"
  part="$dest.part"
  if [ -f "$dest" ] && [ "$(size_of "$dest")" = "$bytes" ] && [ "$(sha256_of "$dest")" = "$sha" ]; then
    check_png "$dest" "$width" "$height" "$ctype"
    count=$((count + 1))
    continue
  fi
  rm -f "$dest"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$bytes" ]; then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  if [ ! -f "$part" ] || [ "$(size_of "$part")" != "$bytes" ]; then
    curl --fail --location --silent --show-error \
      --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$FILES_BASE/$file_id/file_downloaded"
  fi
  if [ "$(size_of "$part")" != "$bytes" ] || [ "$(sha256_of "$part")" != "$sha" ]; then
    echo "FATAL: $name bytes=$(size_of "$part") sha256=$(sha256_of "$part") expected bytes=$bytes sha256=$sha; partial removed, re-run to fetch again" >&2
    rm -f "$part"
    exit 1
  fi
  check_png "$part" "$width" "$height" "$ctype"
  mv "$part" "$dest"
  count=$((count + 1))
  echo "downloaded file=images/EL/$name bytes=$bytes"
done 3< "$PINS"

if [ "$count" != 84 ]; then
  echo "FATAL: $count EL images present, expected 84" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID el_images=$count"
