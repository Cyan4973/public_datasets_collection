#!/usr/bin/env bash
# Fetch, for each of the 6 pinned DrivAerML boundary VTPs (run_1, run_100,
# run_200, run_300, run_400, run_500 at the pinned HF revision), two HTTP Range
# slices only:
#   - bytes 0-2047: VTK XML header (VTKFile attributes, Piece counts)
#   - the Polys window [conn_b64_start - 256, offsets_b64_end + 127]: the
#     inline-base64 connectivity block with its opening tag, the adjacent
#     offsets block (validation only, never emitted) and the following
#     '</Polys><CellData>' tags. Offsets are pinned in selection.tsv by
#     discover.sh. About 220-235 MB per run.
# Window ranges resume by re-requesting the missing tail; every response
# segment must be 206 with the exact Content-Range over the pinned file size,
# a CDN ETag equal to the pinned xet hash and an X-Linked-Etag equal to the
# pinned LFS sha256. Every window is then decoded and its tags, headers and
# polygon-mesh structure validated. Whole VTPs, volume_*.vtu, slices/ and the
# CellData flow fields are never fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_drivaerml_boundary_surface_mesh_connectivity_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REVISION="5d448b209bf654503c64ce7261c34fa125f46392"
HF="https://huggingface.co"
API_INFO_URL="$HF/api/datasets/neashton/drivaerml/revision/$REVISION?expand%5B%5D=cardData&expand%5B%5D=sha&expand%5B%5D=gated&expand%5B%5D=private&expand%5B%5D=disabled"
PATHS_INFO_URL="$HF/api/datasets/neashton/drivaerml/paths-info/$REVISION"
RESOLVE_BASE="$HF/datasets/neashton/drivaerml/resolve/$REVISION"
SELECTION="$RECIPE_DIR/selection.tsv"
EXPECTED_SELECTION_SHA256="4a1324dd3884efc1047219a786b32b7b79461bca5975c698987cfb2a2763f792"
HELPER="$RECIPE_DIR/scripts/drivaerml_conn.py"
HEAD_BYTES=2048
WINDOW_PRE=256
WINDOW_POST=128
MAX_ATTEMPTS=40
UA="openzl-public-datasets-drivaerml/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/heads" "$DOWNLOAD_DIR/polys"
fi
rm -f "$DOWNLOAD_DIR/DOWNLOAD_OK"
mkdir -p "$DOWNLOAD_DIR/meta" "$DOWNLOAD_DIR/heads" "$DOWNLOAD_DIR/polys"

actual_sel="$(sha256sum "$SELECTION" | awk '{print $1}')"
if [ "$actual_sel" != "$EXPECTED_SELECTION_SHA256" ]; then
  echo "FATAL: selection.tsv sha256 $actual_sel != pinned $EXPECTED_SELECTION_SHA256" >&2
  exit 1
fi
python3 -I "$HELPER" selftest

small_get() {  # url output
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-all-errors --connect-timeout 30 --max-time 180 \
    --max-filesize 5000000 --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1. Identity, access and license of the pinned revision.
small_get "$API_INFO_URL" "$DOWNLOAD_DIR/meta/api_info.json"
small_get "$RESOLVE_BASE/README.md" "$DOWNLOAD_DIR/meta/README.md"
small_get "$RESOLVE_BASE/LICENSE.txt" "$DOWNLOAD_DIR/meta/LICENSE.txt"
python3 -I "$HELPER" check-meta --api-info "$DOWNLOAD_DIR/meta/api_info.json" \
  --readme "$DOWNLOAD_DIR/meta/README.md" --license "$DOWNLOAD_DIR/meta/LICENSE.txt"

# 2. Every selected VTP still exists at the revision with the pinned size,
#    LFS sha256 and xet hash.
tail -n +2 "$SELECTION" | cut -f2 | sed -e 's#/#%2F#g' -e 's#^#paths=#' | paste -sd '&' - | tr -d '\n' \
  > "$DOWNLOAD_DIR/meta/paths_form.txt"
rm -f "$DOWNLOAD_DIR/meta/paths_info.json.part"
curl --fail --silent --show-error --retry 6 --retry-all-errors --connect-timeout 30 --max-time 180 \
  --user-agent "$UA" -X POST --data "@$DOWNLOAD_DIR/meta/paths_form.txt" \
  --output "$DOWNLOAD_DIR/meta/paths_info.json.part" "$PATHS_INFO_URL"
mv "$DOWNLOAD_DIR/meta/paths_info.json.part" "$DOWNLOAD_DIR/meta/paths_info.json"
python3 -I "$HELPER" check-paths --selection "$SELECTION" "$DOWNLOAD_DIR/meta/paths_info.json"

# Liveness: one-byte range GET (following the CDN redirect) on the first file.
first_path="$(awk -F'\t' 'NR==2{print $2}' "$SELECTION")"
curl --fail --silent --show-error --location --max-time 60 --range 0-0 \
  --user-agent "$UA" --output /dev/null "$RESOLVE_BASE/$first_path"
echo "liveness_ok path=$first_path"

# Small range (head prefix): single request, exact size, headers kept.
fetch_small() {  # repo_path start end size lfs xet output
  local want=$(($3 - $2 + 1)) attempt
  if [ -s "$7" ] && [ -s "$7.http" ] && [ "$(wc -c < "$7" | tr -d ' ')" = "$want" ]; then
    return 0
  fi
  for attempt in 1 2 3 4 5; do
    rm -f "$7.part" "$7.http.part"
    if curl --fail --silent --show-error --location --proto-redir =https \
        --retry 6 --retry-all-errors --connect-timeout 30 --max-time 120 \
        --max-filesize $((want + 4096)) --range "$2-$3" --user-agent "$UA" \
        --dump-header "$7.http.part" --output "$7.part" "$RESOLVE_BASE/$1" < /dev/null \
      && [ "$(wc -c < "$7.part" | tr -d ' ')" = "$want" ] \
      && python3 -I "$HELPER" check-http --http "$7.http.part" --start "$2" --end "$3" --size "$4" --lfs "$5" --xet "$6"; then
      mv "$7.http.part" "$7.http"
      mv "$7.part" "$7"
      return 0
    fi
    echo "WARN: small range $1 $2-$3 failed (attempt $attempt)" >&2
    sleep 30
  done
  echo "FATAL: could not fetch $1 range $2-$3" >&2
  return 1
}

# Large window: resumable by re-requesting [start + have, end]. Each segment is
# fetched to a scratch file, its response headers validated (206, exact
# Content-Range, pinned ETag/X-Linked-Etag) before it is appended, and its
# header dump kept as <out>.http.d/seg_<absolute start>.http. Stalls abort via
# --speed-limit/--speed-time; there is no overall --max-time.
fetch_window() {  # repo_path start end size lfs xet output
  local path="$1" start="$2" end="$3" size="$4" lfs="$5" xet="$6" out="$7"
  local want=$((end - start + 1)) attempt have s
  if [ -s "$out" ] && [ -d "$out.http.d" ] && [ "$(wc -c < "$out" | tr -d ' ')" = "$want" ]; then
    echo "reuse $out"
    return 0
  fi
  rm -f "$out"
  if [ ! -f "$out.part" ]; then
    rm -rf "$out.http.d"
  fi
  mkdir -p "$out.http.d"
  for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
    have=0
    [ -f "$out.part" ] && have="$(wc -c < "$out.part" | tr -d ' ')"
    if [ "$have" -eq "$want" ]; then
      mv "$out.part" "$out"
      return 0
    fi
    if [ "$have" -gt "$want" ]; then
      echo "WARN: $out.part larger than the window; restarting" >&2
      rm -rf "$out.part" "$out.http.d"
      mkdir -p "$out.http.d"
      continue
    fi
    s=$((start + have))
    rm -f "$out.seg" "$out.seg.http"
    curl --fail --silent --show-error --location --proto-redir =https \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want - have + 4096)) --range "$s-$end" --user-agent "$UA" \
      --dump-header "$out.seg.http" --output "$out.seg" "$RESOLVE_BASE/$path" < /dev/null \
      || echo "WARN: curl interrupted for $path range $s-$end (attempt $attempt)" >&2
    if [ -s "$out.seg" ] && python3 -I "$HELPER" check-http --http "$out.seg.http" --start "$s" --end "$end" \
        --size "$size" --lfs "$lfs" --xet "$xet"; then
      mv "$out.seg.http" "$out.http.d/seg_$s.http"
      if [ "$have" -eq 0 ]; then
        mv "$out.seg" "$out.part"
      else
        cat "$out.seg" >> "$out.part"
        rm -f "$out.seg"
      fi
      echo "[$(date -Is)] $path segment from $s: now $(wc -c < "$out.part" | tr -d ' ')/$want bytes"
    else
      rm -f "$out.seg" "$out.seg.http"
      echo "WARN: discarded invalid/empty segment for $path from $s (attempt $attempt)" >&2
      sleep 30
    fi
  done
  echo "FATAL: could not complete $path window $start-$end after $MAX_ATTEMPTS attempts" >&2
  return 1
}

# 3. Header prefixes and Polys windows.
count=0
while IFS=$'\t' read -r run path size lfs xet _np _npolys _count _hdr conn_start _conn_end _off_start off_end; do
  [ "$run" = "run" ] && continue
  stem="$(printf 'run_%03d' "$run")"
  fetch_small "$path" 0 $((HEAD_BYTES - 1)) "$size" "$lfs" "$xet" "$DOWNLOAD_DIR/heads/$stem.head.bin"
  fetch_window "$path" $((conn_start - WINDOW_PRE)) $((off_end + WINDOW_POST - 1)) "$size" "$lfs" "$xet" \
    "$DOWNLOAD_DIR/polys/$stem.polys_window.bin"
  count=$((count + 1))
  echo "[$(date -Is)] fetched $path ($count)"
done < "$SELECTION"

# 4. Validate every response segment and the decoded mesh structure.
python3 -I "$HELPER" check-download --selection "$SELECTION" --download-dir "$DOWNLOAD_DIR"
date -Is > "$DOWNLOAD_DIR/DOWNLOAD_OK"
echo "[$(date -Is)] download done runs=$count"
