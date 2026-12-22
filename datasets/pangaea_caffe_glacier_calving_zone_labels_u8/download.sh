#!/usr/bin/env bash
# Range-download, from the single 2,858,650,015-byte CaFFe data_raw.zip on PANGAEA
# (doi:10.1594/PANGAEA.940950, CC BY 4.0), only:
#   1. the central directory + EOCD tail (394,733 bytes; sha256 pinned), used to
#      re-validate the pinned member table scripts/members.tsv;
#   2. the 86 selected data_raw/zones/*_zones.png members (every 8th zone map in
#      basename order), each as [local header .. end of deflate data].
# The 2.83 GB of SAR amplitude PNGs and the rest of the archive are never fetched.
# Total ~3.75 MB.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="pangaea_caffe_glacier_calving_zone_labels_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/scripts/members.tsv"
TOOL="$RECIPE_DIR/scripts/caffe_zones.py"
URL="https://download.pangaea.de/dataset/940950/files/data_raw.zip"
ZIP_SIZE=2858650015
CD_OFFSET=2858255282
TAIL_SHA256="c15076f4387ebbf05b52b29fdf369ea8063968f0c63622236095ea8240ed007b"
EXPECTED_SELECTED=86
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

# Fetch one byte range of the zip into $out; require HTTP 206 and an exact Content-Range.
fetch_range() {
  local start="$1" end="$2" out="$3"
  local part="$out.part" hdr="$out.headers"
  local want_len=$((end - start + 1))
  local attempt code cr actual
  for attempt in 1 2 3 4 5; do
    rm -f "$part" "$hdr"
    code="$(curl -fsSL --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      -r "${start}-${end}" -D "$hdr" -o "$part" -w '%{http_code}' "$URL" || true)"
    if [[ "$code" != "206" ]]; then
      echo "attempt $attempt: HTTP $code for range ${start}-${end} (expected 206)" >&2
      sleep 5
      continue
    fi
    cr="$(grep -i '^content-range:' "$hdr" | tail -n 1 | tr -d '\r' | awk '{print $3}')"
    if [[ "$cr" != "${start}-${end}/${ZIP_SIZE}" ]]; then
      echo "content-range mismatch: got '$cr' want '${start}-${end}/${ZIP_SIZE}' (archive changed?)" >&2
      exit 1
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$want_len" ]]; then
      echo "attempt $attempt: got $actual bytes, want $want_len" >&2
      continue
    fi
    rm -f "$hdr"
    mv "$part" "$out"
    return 0
  done
  echo "failed to fetch range ${start}-${end}" >&2
  exit 1
}

TAIL="$DOWNLOAD_DIR/data_raw.zip.cd_eocd.bin"
if [[ ! -f "$TAIL" ]] || ! echo "$TAIL_SHA256  $TAIL" | sha256sum -c --status; then
  fetch_range "$CD_OFFSET" "$((ZIP_SIZE - 1))" "$TAIL"
fi
echo "$TAIL_SHA256  $TAIL" | sha256sum -c --status || { echo "central directory sha256 mismatch" >&2; exit 1; }
python3 -I "$TOOL" check-cd --tail "$TAIL" --table "$TABLE"

mapfile -t JOBS < <(python3 -I "$TOOL" list --table "$TABLE")
[[ "${#JOBS[@]}" -eq "$EXPECTED_SELECTED" ]] || { echo "expected $EXPECTED_SELECTED selected members, got ${#JOBS[@]}" >&2; exit 1; }

done_count=0
fetched=0
for job in "${JOBS[@]}"; do
  IFS=$'\t' read -r base start end length <<<"$job"
  target="$DOWNLOAD_DIR/$base.zipmember"
  if [[ -f "$target" ]] && python3 -I "$TOOL" check-member --table "$TABLE" --basename "$base" --file "$target" 2>/dev/null; then
    done_count=$((done_count + 1))
    continue
  fi
  fetch_range "$start" "$end" "$target"
  # Local header (name, method, header length), deflate integrity, CD size + CRC32, PNG IHDR.
  if ! python3 -I "$TOOL" check-member --table "$TABLE" --basename "$base" --file "$target"; then
    mv "$target" "$target.invalid"
    echo "invalid member payload: $base" >&2
    exit 1
  fi
  done_count=$((done_count + 1))
  fetched=$((fetched + length))
  echo "[$(date -Is)] $done_count/${#JOBS[@]} $base ok ($length bytes)"
done

count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name '*_zones.png.zipmember' | wc -l)"
[[ "$count" -eq "$EXPECTED_SELECTED" ]] || { echo "expected $EXPECTED_SELECTED members on disk, found $count" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$done_count fetched_this_run=$fetched"
