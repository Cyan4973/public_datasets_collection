#!/usr/bin/env bash
# Range-download only the 103 pinned members of ipd_val.zip (BOP IPD validation split, Intrinsic;
# HF bop-benchmark/ipd at the pinned revision): 44 val/<scene>/aolp_cam1/<frame>.png and the 44
# matching val/<scene>/dolp_cam1/<frame>.png real polarization-camera frames (frame positions 0, 2, 4
# of each of the 15 validation scenes; positions 0, 2 in the 4-frame scene 000004) plus the 15
# val/<scene>/scene_camera_cam1.json files. Each member's byte range (local file header + deflate data,
# ending right before the next zip entry) is fetched with an HTTP Range request through the HF resolve
# redirect. The response must be 206 with an exact Content-Range whose total equals the pinned zip
# size, and the redirect hop must carry the pinned LFS sha256 as X-Linked-ETag. The member is then
# validated (local header name/method, sizes incl. ZIP64 local extra, CRC32 vs the pinned central
# directory entry, PNG IHDR 3840x2160 8-bit gray non-interlaced, or scene_camera_cam1.json with a cam_K
# for every selected frame), inflated, and stored as the original file.
# ~554.6 MB is transferred; the 6.07 GB zip is never downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bop_ipd_val_polarization_camera_aolp_dolp_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/scripts/members.tsv"
TOOL="$RECIPE_DIR/scripts/ipdpol.py"
URL="https://huggingface.co/datasets/bop-benchmark/ipd/resolve/1fe57dbe4807598088c145a15c5bf94084e34191/ipd_val.zip"
ZIP_SIZE=6071197868
LFS_SHA256="da5cfa79c67235994375baaebc83919dd6b2c5296d4b75712e53dc9954666884"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

mapfile -t JOBS < <(python3 -I "$TOOL" list --table "$TABLE")
echo "pinned members: ${#JOBS[@]}"
[[ "${#JOBS[@]}" -eq 103 ]] || { echo "expected 103 pinned members (15 scene_camera_cam1.json + 44 AoLP + 44 DoLP PNGs)" >&2; exit 1; }

done_count=0
fetched_bytes=0
for job in "${JOBS[@]}"; do
  IFS=$'\t' read -r member start end length <<<"$job"
  target="$DOWNLOAD_DIR/$member"
  if [[ -f "$target" ]] && python3 -I "$TOOL" check --table "$TABLE" --member "$member" --file "$target"; then
    done_count=$((done_count + 1))
    continue
  fi
  mkdir -p "$(dirname "$target")"
  part="$target.range.part"
  hdr="$target.headers.part"
  ok=0
  for attempt in 1 2 3 4 5 6; do
    rm -f "$part" "$hdr"
    code="$(curl -fsSL --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      -r "${start}-${end}" -D "$hdr" -o "$part" -w '%{http_code}' "$URL" || true)"
    if [[ "$code" != "206" ]]; then
      echo "attempt $attempt: $member HTTP '$code' (expected 206 partial content)" >&2
      sleep $((attempt * 10))
      continue
    fi
    cr="$(grep -i '^content-range:' "$hdr" | tail -n 1 | tr -d '\r' | awk '{print $3}')"
    if [[ "$cr" != "${start}-${end}/${ZIP_SIZE}" ]]; then
      echo "content-range mismatch for $member: got '$cr' want '${start}-${end}/${ZIP_SIZE}' (upstream zip changed?)" >&2
      exit 1
    fi
    linked="$(grep -i '^x-linked-etag:' "$hdr" | tail -n 1 | tr -d '\r"' | awk '{print $2}')"
    if [[ "$linked" != "$LFS_SHA256" ]]; then
      echo "X-Linked-ETag mismatch for $member: got '$linked' want '$LFS_SHA256' (pinned revision changed?)" >&2
      exit 1
    fi
    actual="$(stat -c %s "$part")"
    if [[ "$actual" != "$length" ]]; then
      echo "attempt $attempt: $member got $actual bytes, want $length" >&2
      continue
    fi
    ok=1
    break
  done
  [[ "$ok" == 1 ]] || { echo "failed to fetch $member" >&2; exit 1; }
  python3 -I "$TOOL" extract --table "$TABLE" --member "$member" --range-file "$part" --out "$target"
  rm -f "$part" "$hdr"
  done_count=$((done_count + 1))
  fetched_bytes=$((fetched_bytes + length))
  if (( done_count % 10 == 0 )); then echo "[$(date -Is)] $done_count/${#JOBS[@]} members ok"; fi
done

aolp_count="$(find "$DOWNLOAD_DIR" -path '*/aolp_cam1/*.png' -type f | wc -l)"
dolp_count="$(find "$DOWNLOAD_DIR" -path '*/dolp_cam1/*.png' -type f | wc -l)"
cam_count="$(find "$DOWNLOAD_DIR" -name 'scene_camera_cam1.json' -type f | wc -l)"
[[ "$aolp_count" -eq 44 && "$dolp_count" -eq 44 && "$cam_count" -eq 15 ]] || {
  echo "expected 44 AoLP + 44 DoLP PNGs + 15 scene_camera_cam1.json, found $aolp_count + $dolp_count + $cam_count" >&2; exit 1; }
leftover="$(find "$DOWNLOAD_DIR" -name '*.part' -o -name '*.tmp' | wc -l)"
[[ "$leftover" -eq 0 ]] || { echo "leftover partial files: $leftover" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$done_count fetched_this_run=$fetched_bytes"
