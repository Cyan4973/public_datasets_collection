#!/usr/bin/env bash
# Range-download only the 450 pinned members of hb_train_pbr.zip (BOP HomebrewedDB PBR-BlenderProc4BOP
# training renders, CC0 1.0) at the pinned Hugging Face revision: each of the 50 scenes'
# scene_camera.json plus 8 evenly spaced depth PNGs per scene (frames 0,125,...,875 of 0..999).
# Each member's byte range (local file header + deflate data, ending right before the next member)
# is fetched with an HTTP Range request through the HF resolve redirect. The response must be 206
# with an exact Content-Range whose total equals the pinned zip size, and the redirect hop must carry
# the pinned LFS sha256 as X-Linked-ETag. The member is then validated (local header name/method,
# sizes, CRC32 vs the pinned central directory entry, PNG IHDR 640x480 16-bit gray, or
# scene_camera.json depth_scale 0.1 for the selected frames), inflated, and stored as the original
# file. ~131.3 MB is transferred; the 23.7 GB zip is never downloaded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bop_hb_blenderproc_pbr_rendered_depth_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/scripts/members.tsv"
TOOL="$RECIPE_DIR/scripts/hbpbr.py"
URL="https://huggingface.co/datasets/bop-benchmark/hb/resolve/985ebaef7b1bd4bffb2039f18dd81faa647fd060/hb_train_pbr.zip"
ZIP_SIZE=23738651296
LFS_SHA256="f51a0479a341052af8db036cbba99842a5832762fd825db841a2ce0f821b29bd"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

mapfile -t JOBS < <(python3 -I "$TOOL" list --table "$TABLE")
echo "pinned members: ${#JOBS[@]}"
[[ "${#JOBS[@]}" -eq 450 ]] || { echo "expected 450 pinned members (50 scene_camera.json + 400 depth PNGs)" >&2; exit 1; }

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
  if (( done_count % 25 == 0 )); then echo "[$(date -Is)] $done_count/${#JOBS[@]} members ok"; fi
done

png_count="$(find "$DOWNLOAD_DIR" -path '*/depth/*.png' -type f | wc -l)"
cam_count="$(find "$DOWNLOAD_DIR" -name 'scene_camera.json' -type f | wc -l)"
[[ "$png_count" -eq 400 && "$cam_count" -eq 50 ]] || { echo "expected 400 PNGs + 50 scene_camera.json, found $png_count + $cam_count" >&2; exit 1; }
leftover="$(find "$DOWNLOAD_DIR" -name '*.part' -o -name '*.tmp' | wc -l)"
[[ "$leftover" -eq 0 ]] || { echo "leftover partial files: $leftover" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$done_count fetched_this_run=$fetched_bytes"
