#!/usr/bin/env bash
# Range-download the STORED <asset>_2K-PNG_AmbientOcclusion.png member of pinned ambientCG
# PBRProcedural 2K-PNG zips (CC0). Only the member's local file header + PNG bytes are
# fetched; the rest of each zip is never downloaded.
#
# Selection (scripts/ao.py, "plan"): 97 slots of 8 consecutive assets in assetId order.
# For each slot the rank-0 asset is fetched first; if its pinned IHDR is not 2048x2048
# 8-bit gray, or its decoded map is dominated by one value (mode share >= 0.80), the next
# asset of the same slot is fetched, and so on. Rounds repeat until every slot is resolved.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ambientcg_procedural_ambient_occlusion_maps_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TABLE="$RECIPE_DIR/scripts/assets.tsv"
TOOL="$RECIPE_DIR/scripts/ao.py"
mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

python3 -I "$TOOL" selftest

fetched_bytes=0
fetched_members=0
for round in 1 2 3 4 5 6 7 8 9; do
  mapfile -t JOBS < <(python3 -I "$TOOL" plan --table "$TABLE" --download-dir "$DOWNLOAD_DIR")
  echo "[$(date -Is)] round $round: ${#JOBS[@]} members to fetch"
  [[ "${#JOBS[@]}" -eq 0 ]] && break
  [[ "$round" -lt 9 ]] || { echo "selection did not converge" >&2; exit 1; }
  for job in "${JOBS[@]}"; do
    IFS=$'\t' read -r asset zip_size start end length <<<"$job"
    target="$DOWNLOAD_DIR/${asset}_2K-PNG_AmbientOcclusion.png"
    part="$DOWNLOAD_DIR/${asset}.member.part"
    hdr="$DOWNLOAD_DIR/${asset}.headers.part"
    url="https://ambientcg.com/get?file=${asset}_2K-PNG.zip"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$part" "$hdr"
      # Members are 8 KB - 4 MB; stall detection instead of a hard time limit.
      code="$(curl -fsSL --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
        -r "${start}-${end}" -D "$hdr" -o "$part" -w '%{http_code}' "$url" || true)"
      if [[ "$code" != "206" ]]; then
        echo "attempt $attempt: $asset HTTP $code (expected 206 partial content)" >&2
        sleep 5
        continue
      fi
      # Last Content-Range (after the 302 to the CDN) must be exact and report the pinned zip size.
      cr="$(grep -i '^content-range:' "$hdr" | tail -n 1 | tr -d '\r' | awk '{print $3}')"
      if [[ "$cr" != "${start}-${end}/${zip_size}" ]]; then
        echo "content-range mismatch for $asset: got '$cr' want '${start}-${end}/${zip_size}'" >&2
        exit 1
      fi
      actual="$(stat -c %s "$part")"
      if [[ "$actual" != "$length" ]]; then
        echo "attempt $attempt: $asset got $actual bytes, want $length" >&2
        continue
      fi
      ok=1
      break
    done
    [[ "$ok" == 1 ]] || { echo "failed to fetch $asset" >&2; exit 1; }
    # Validates local header (STORED, name, sizes), CRC32 vs pinned central directory, IHDR.
    python3 -I "$TOOL" extract --table "$TABLE" --asset "$asset" --range-file "$part" --out "$target"
    rm -f "$part" "$hdr"
    fetched_members=$((fetched_members + 1))
    fetched_bytes=$((fetched_bytes + length))
    echo "[$(date -Is)] round $round $asset ok ($length bytes)"
  done
done

png_count="$(find "$DOWNLOAD_DIR" -maxdepth 1 -name '*_2K-PNG_AmbientOcclusion.png' | wc -l)"
echo "[$(date -Is)] download done dataset=$DATASET_ID members_on_disk=$png_count fetched_this_run=$fetched_members bytes_this_run=$fetched_bytes"
