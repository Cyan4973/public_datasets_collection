#!/usr/bin/env bash
# Fetch the pinned Materials Cloud Archive record rfcdy-wcy32 resources:
#   record API JSON (license + checksum evidence), README.txt, Data.7z (408,780,659 B).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="materialscloud_2d_soc_wannier90_hr_hopping_real_f64"
RECORD="rfcdy-wcy32"
API_URL="https://archive.materialscloud.org/api/records/$RECORD"
README_URL="https://archive.materialscloud.org/records/$RECORD/files/README.txt?download=1"
ARCHIVE_URL="https://archive.materialscloud.org/records/$RECORD/files/Data.7z?download=1"
EXPECTED_ARCHIVE_BYTES=408780659
EXPECTED_ARCHIVE_MD5="1d261e780f092b8c7c1f2e051855c798"
EXPECTED_README_MD5="aedc173ccb0587b13fad1cbbcd5f58cc"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-collection/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. Record metadata: license and pinned file checksum must match.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
  --user-agent "$UA" --output "$DOWNLOAD_DIR/record.json.part" "$API_URL"
mv "$DOWNLOAD_DIR/record.json.part" "$DOWNLOAD_DIR/record.json"
python3 -I - "$DOWNLOAD_DIR/record.json" "$EXPECTED_ARCHIVE_BYTES" "$EXPECTED_ARCHIVE_MD5" <<'PY'
import json, sys
rec = json.load(open(sys.argv[1]))
assert rec["id"] == "rfcdy-wcy32", rec.get("id")
assert rec["pids"]["doi"]["identifier"] == "10.24435/materialscloud:yv-h7"
rights = [r.get("id") for r in rec["metadata"].get("rights", [])]
if rights != ["cc-by-4.0"]:
    raise SystemExit(f"FATAL: unexpected record rights {rights}")
entry = rec["files"]["entries"]["Data.7z"]
if entry["size"] != int(sys.argv[2]) or entry["checksum"] != "md5:" + sys.argv[3]:
    raise SystemExit(f"FATAL: record Data.7z size/checksum changed: {entry['size']} {entry['checksum']}")
print("record_ok id=rfcdy-wcy32 rights=cc-by-4.0 data7z_md5=" + sys.argv[3])
PY

# 2. README.txt (small, pinned md5).
if [ ! -s "$DOWNLOAD_DIR/README.txt" ]; then
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 120 \
    --user-agent "$UA" --output "$DOWNLOAD_DIR/README.txt.part" "$README_URL"
  mv "$DOWNLOAD_DIR/README.txt.part" "$DOWNLOAD_DIR/README.txt"
fi
echo "$EXPECTED_README_MD5  $DOWNLOAD_DIR/README.txt" | md5sum --check --status \
  || { echo "FATAL: README.txt md5 mismatch" >&2; exit 1; }
grep -q "210 materials" "$DOWNLOAD_DIR/README.txt" && grep -q "216 materials" "$DOWNLOAD_DIR/README.txt" \
  || { echo "FATAL: README.txt does not describe the 210+216 Wannier Hamiltonians" >&2; exit 1; }

# 3. Data.7z: resumable, stall-bounded (the stable URL 303-redirects to a signed CSCS URL).
archive="$DOWNLOAD_DIR/Data.7z"
if [ -s "$archive" ] && [ "$(wc -c < "$archive" | tr -d ' ')" = "$EXPECTED_ARCHIVE_BYTES" ]; then
  echo "cache_hit path=$archive"
else
  echo "downloading url=$ARCHIVE_URL expected_bytes=$EXPECTED_ARCHIVE_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$archive.part" "$ARCHIVE_URL"
  mv "$archive.part" "$archive"
fi
actual="$(wc -c < "$archive" | tr -d ' ')"
if [ "$actual" != "$EXPECTED_ARCHIVE_BYTES" ]; then
  echo "FATAL: Data.7z size mismatch expected=$EXPECTED_ARCHIVE_BYTES actual=$actual" >&2
  rm -f "$archive"
  exit 1
fi
echo "$EXPECTED_ARCHIVE_MD5  $archive" | md5sum --check --status \
  || { echo "FATAL: Data.7z md5 mismatch" >&2; rm -f "$archive"; exit 1; }

# 4. Semantic check: valid 7z header listing the 216 + 210 aiida_hr.dat members with CRCs.
python3 -I "$RECIPE_DIR/scripts/wannier_hr.py" inspect --archive "$archive"
echo "sha256=$(sha256sum "$archive" | cut -d' ' -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
