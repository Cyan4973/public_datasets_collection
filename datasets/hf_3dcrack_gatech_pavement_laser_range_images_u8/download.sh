#!/usr/bin/env bash
# Download the pinned 3DCrack v1 archive (raw/3DCrack_v1.zip, 238,011,522 B)
# and the dataset card README.md (licence evidence) from the Hugging Face
# dataset THiNK327/3DCrack at a fixed revision. Resumable; rejects payloads
# whose size, MD5, SHA-256 or zip/PNG structure differ from the pins.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_3dcrack_gatech_pavement_laser_range_images_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
UA="openzl-public-datasets-3dcrack/1.0"
export PYTHONDONTWRITEBYTECODE=1

REV="954cbf1c226c00f58f5a3b52fe532e0a982793c5"
BASE="https://huggingface.co/datasets/THiNK327/3DCrack/resolve/$REV"
ZIP_URL="$BASE/raw/3DCrack_v1.zip"
ZIP_BYTES=238011522
ZIP_MD5="62188344ebdb4a4fef2618de9471df50"
ZIP_SHA256="cf155a803d66b62871b301f3f1b2ae5bc194d81d02d5c0be6ea2099d2b5fcf3c"
README_URL="$BASE/README.md"
README_BYTES=5474
README_SHA256="776305c4d8157ff254d2ab09a8c6580142d62e663712954d7a631f922831038a"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

size_of() { stat -L -c %s "$1"; }

# Shell pins must agree with scripts/crack_pins.py.
python3 - "$SCRIPTS" "$ZIP_URL" "$ZIP_BYTES" "$ZIP_MD5" "$ZIP_SHA256" "$README_URL" "$README_BYTES" "$README_SHA256" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import crack_pins as P
got = sys.argv[2:]
want = [P.ZIP_URL, str(P.ZIP_BYTES), P.ZIP_MD5, P.ZIP_SHA256, P.README_URL, str(P.README_BYTES), P.README_SHA256]
if got != want:
    raise SystemExit(f"FATAL: download.sh pins disagree with scripts/crack_pins.py: {got} vs {want}")
print("pins_consistent=ok")
PY

# 1. Dataset card (licence evidence: front matter 'license: cc-by-4.0' and the
#    '## License' CC BY 4.0 section).
readme="$DOWNLOAD_DIR/README.md"
if [ -f "$readme" ] && [ "$(size_of "$readme")" = "$README_BYTES" ] \
   && [ "$(sha256sum "$readme" | awk '{print $1}')" = "$README_SHA256" ]; then
  echo "cache_hit file=README.md"
else
  rm -f "$readme" "$readme.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 120 --max-filesize 1000000 --user-agent "$UA" --output "$readme.part" "$README_URL"
  mv "$readme.part" "$readme"
fi
if ! python3 "$SCRIPTS/crack_build.py" check-readme "$readme"; then
  rm -f "$readme"
  exit 1
fi

# 2. The archive (resumable, stall-bounded rather than time-bounded).
zip="$DOWNLOAD_DIR/3DCrack_v1.zip"
part="$zip.part"
if [ -f "$zip" ] && [ "$(size_of "$zip")" = "$ZIP_BYTES" ]; then
  echo "cache_hit file=3DCrack_v1.zip (re-checking checksums)"
else
  rm -f "$zip"
  if [ -f "$part" ] && [ "$(size_of "$part")" -gt "$ZIP_BYTES" ]; then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  attempt=0
  while [ ! -f "$part" ] || [ "$(size_of "$part")" -lt "$ZIP_BYTES" ]; do
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 6 ]; then
      echo "FATAL: archive still incomplete after 6 attempts; re-run to resume" >&2
      exit 1
    fi
    have=0; [ -f "$part" ] && have="$(size_of "$part")"
    echo "fetch file=3DCrack_v1.zip resume_from=$have attempt=$attempt"
    curl --fail --location --silent --show-error -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$part" "$ZIP_URL" \
      || { echo "curl exited non-zero (attempt $attempt)"; sleep 5; }
  done
  if [ "$(size_of "$part")" != "$ZIP_BYTES" ]; then
    echo "FATAL: archive is $(size_of "$part") bytes, expected $ZIP_BYTES" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$zip"
fi

got_md5="$(md5sum "$zip" | awk '{print $1}')"
got_sha="$(sha256sum "$zip" | awk '{print $1}')"
if [ "$got_md5" != "$ZIP_MD5" ] || [ "$got_sha" != "$ZIP_SHA256" ]; then
  echo "FATAL: archive checksum mismatch md5=$got_md5 sha256=$got_sha; removed" >&2
  rm -f "$zip"
  exit 1
fi
echo "checksums_ok md5=$got_md5 sha256=$got_sha"

# 3. Semantic check: 4,536 entries, 1,139/245/250 img PNGs (all 512x624
#    8-bit grayscale, non-interlaced), 870/185/197 CVM files.
if ! python3 "$SCRIPTS/crack_build.py" check-zip "$zip"; then
  echo "FATAL: archive failed structural validation; removed" >&2
  rm -f "$zip"
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$((ZIP_BYTES + README_BYTES))"
