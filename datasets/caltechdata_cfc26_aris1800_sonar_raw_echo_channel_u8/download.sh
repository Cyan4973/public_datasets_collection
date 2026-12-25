#!/usr/bin/env bash
# Fetch the pinned CFC26 (CaltechDATA c4y7r-zrc03, CC BY 4.0) resources:
#   - the record JSON (licence and size evidence) and metadata.tar.gz,
#   - frames_unwarped_3_channel_dungeness.tar whole (182,169,600 bytes),
#   - 24 + 72 evenly spaced 8 MiB byte-range windows of the chemainus and
#     elwha unwarped tars (plan pinned in scripts/windows.tsv), each read with
#     If-Match on the pinned object ETag.
# Then run the semantic checks (cfc_build.py check-download).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="caltechdata_cfc26_aris1800_sonar_raw_echo_channel_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SCRIPTS="$RECIPE_DIR/scripts"
RECORD_API="https://data.caltech.edu/api/records/c4y7r-zrc03"
RECORD_FILES="https://data.caltech.edu/records/c4y7r-zrc03/files"
OSN="https://caltech1.osn.mghpcc.org/cfc26/frames/unwarped/3_channel"
UA="openzl-public-datasets-cfc26/1.0"
WINDOW_BYTES=8388608
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR/windows" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# Pin-plan sanity (windows.tsv must equal the computed plan).
python3 -I - "$SCRIPTS" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import cfc_common as cc
from pathlib import Path
rows = cc.load_pins(Path(sys.argv[1]))
print(f"pins_ok windows={len(rows)} bytes={sum(r['length'] for r in rows)}")
PY

CURL=(--fail --silent --show-error --location --user-agent "$UA"
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 120)

# 1. Record JSON (licence and file-size evidence; checked in step 5).
curl "${CURL[@]}" --max-filesize 5000000 --output "$DOWNLOAD_DIR/record.json.part" "$RECORD_API"
mv "$DOWNLOAD_DIR/record.json.part" "$DOWNLOAD_DIR/record.json"
echo "record.json bytes=$(stat -c %s "$DOWNLOAD_DIR/record.json")"

# The record's download links must still redirect to the pinned OSN objects.
for site in dungeness chemainus elwha; do
  eff="$(curl "${CURL[@]}" --range 0-0 --output /dev/null --write-out '%{url_effective}' \
    "$RECORD_FILES/frames_unwarped_3_channel_${site}.tar?download=1")"
  if [ "$eff" != "$OSN/$site.tar" ]; then
    echo "FATAL: record link for $site resolves to $eff, expected $OSN/$site.tar" >&2
    exit 1
  fi
  echo "redirect_ok $site -> $eff"
done

# 2. metadata.tar.gz (1,157,457 bytes, MD5 checked in step 5).
meta="$DOWNLOAD_DIR/metadata.tar.gz"
if [ ! -f "$meta" ] || [ "$(stat -c %s "$meta")" != 1157457 ]; then
  rm -f "$meta"
  curl "${CURL[@]}" --max-filesize 2000000 --output "$meta.part" "$RECORD_FILES/metadata.tar.gz?download=1"
  mv "$meta.part" "$meta"
fi
echo "metadata.tar.gz bytes=$(stat -c %s "$meta")"

# 3. dungeness.tar whole, resumable (MD5 = single-part ETag, checked in step 5).
whole="$DOWNLOAD_DIR/dungeness.tar"
if [ ! -f "$whole" ] || [ "$(stat -c %s "$whole")" != 182169600 ]; then
  rm -f "$whole"
  if [ -f "$whole.part" ] && [ "$(stat -c %s "$whole.part")" -gt 182169600 ]; then rm -f "$whole.part"; fi
  if [ ! -f "$whole.part" ] || [ "$(stat -c %s "$whole.part")" != 182169600 ]; then
    curl "${CURL[@]}" --continue-at - --max-filesize 200000000 --output "$whole.part" \
      "$RECORD_FILES/frames_unwarped_3_channel_dungeness.tar?download=1"
  fi
  got="$(stat -c %s "$whole.part")"
  if [ "$got" != 182169600 ]; then
    echo "FATAL: dungeness.tar.part has $got bytes, pinned 182169600 (re-run to resume)" >&2
    exit 1
  fi
  mv "$whole.part" "$whole"
fi
echo "dungeness.tar bytes=$(stat -c %s "$whole")"

# 4. Byte-range windows (If-Match pins the object version; a server that
#    ignored Range would exceed --max-filesize and abort).
declare -A ETAG=(
  [chemainus]='"d2c20d11b03d348708e713690e1792f1-697"'
  [elwha]='"30e11e49573196acecc58286c7879f17-4871"'
)
fetched=0
cached=0
while IFS=$'\t' read -r site k offset length file sha; do
  [ "$site" = "site" ] && continue
  dest="$DOWNLOAD_DIR/windows/$file"
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" = "$length" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$dest.part"
  last=$((offset + length - 1))
  curl "${CURL[@]}" --range "$offset-$last" --header "If-Match: ${ETAG[$site]}" \
    --max-filesize $((WINDOW_BYTES + 65536)) --output "$dest.part" "$OSN/$site.tar"
  got="$(stat -c %s "$dest.part")"
  if [ "$got" != "$length" ]; then
    echo "FATAL: $file returned $got bytes, expected $length" >&2
    rm -f "$dest.part"
    exit 1
  fi
  mv "$dest.part" "$dest"
  fetched=$((fetched + 1))
  if [ $((fetched % 12)) = 0 ]; then echo "windows fetched=$fetched cached=$cached"; fi
done <"$SCRIPTS/windows.tsv"
echo "windows fetched=$fetched cached=$cached"

# 5. Semantic validation: licence id, pinned sizes/MD5, tar structure, PNG
#    IHDR of the first member of each unit, window sha256 pins when present.
#    Invalid windows are deleted so a re-run fetches them again.
python3 -I "$SCRIPTS/cfc_build.py" check-download "$DATA_ROOT"

echo "download_bytes=$(du -sb "$DOWNLOAD_DIR" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
