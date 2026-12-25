#!/usr/bin/env bash
# Range-fetch a deterministic bounded subset of TartanAir V1 left-camera
# segmentation frames from the 36 pinned seg_left.zip archives on the Hugging
# Face hub (theairlabcmu/tartanair @ 65e00180).
#
# No archive is downloaded whole.  Per archive:
#   1. the last 65,536 bytes (EOCD; ZIP64 records handled if present)
#   2. the exact central directory byte range
#   3. for each of 12 slots, the exact local-header-plus-DEFLATE span of the
#      slot's first candidate *_left_seg.npy member; if that frame's most
#      frequent ID covers >= 80% of its pixels, the next candidate of the slot
#      (10 frames further, wrapping inside the slot window, at most 16) is
#      fetched instead.  Every span is validated by local-header vs central
#      directory checks, raw inflate, CRC32 and the .npy header.
# Every range response must be 206 with the exact Content-Range, and the
# resolver redirect must confirm the pinned revision and the archive's LFS
# sha256 (x-linked-etag).  Pieces are cached; re-runs only fetch what is
# missing or invalid.  seg_right archives are never touched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="tartanair_v1_seg_left_airsim_semantic_label_ids_u8"
REVISION="65e00180ea952475878a748543e11e9ec20beaac"
HF_REPO="theairlabcmu/tartanair"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
PY="$RECIPE_DIR/scripts/tartanair_seg.py"
SOURCES="$RECIPE_DIR/sources.tsv"
LOCK="$RECIPE_DIR/selection.lock.tsv"
TAIL_BYTES=65536
SLOTS=12
MAX_STEPS=40
UA="openzl-public-datasets-tartanair-seg/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REVISION"

python3 -I "$PY" selftest

CURL_COMMON=(--fail --silent --show-error --location --globoff
  --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 30
  --speed-limit 1024 --speed-time 120 --user-agent "$UA")

fetch_small() { # url output
  rm -f "$2.part"
  curl "${CURL_COMMON[@]}" --max-time 300 --max-filesize 20000000 --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# --- 1. repository identity, card license, pinned archive list -------------
fetch_small "https://huggingface.co/api/datasets/$HF_REPO/revision/$REVISION" "$DOWNLOAD_DIR/repo_revision.json"
fetch_small "https://huggingface.co/api/datasets/$HF_REPO/tree/$REVISION?recursive=true" "$DOWNLOAD_DIR/repo_tree.json"
python3 -I "$PY" check-repo --repo-json "$DOWNLOAD_DIR/repo_revision.json" \
  --tree-json "$DOWNLOAD_DIR/repo_tree.json" --sources "$SOURCES"
# Project-site license notice (CC BY 4.0).  Logged, not fatal: the site is a
# general lab page whose layout changes; the HF card license above is fatal.
if fetch_small "https://theairlab.org/tartanair-dataset/" "$DOWNLOAD_DIR/tartanair_dataset_page.html"; then
  python3 -I "$PY" check-license-page --page "$DOWNLOAD_DIR/tartanair_dataset_page.html"
else
  echo "WARNING license_page: could not fetch https://theairlab.org/tartanair-dataset/"
fi

# --- 2. per-archive range fetches --------------------------------------------
fetch_range() { # url start end output size etag   (writes output.part)
  local url="$1" start="$2" end="$3" out="$4" size="$5" etag="$6"
  rm -f "$out.part" "$out.headers"
  curl "${CURL_COMMON[@]}" --range "$start-$end" \
    --dump-header "$out.headers" --output "$out.part" "$url"
  python3 -I "$PY" check-headers --headers "$out.headers" --body "$out.part" \
    --size "$size" --etag "$etag" --start "$start" --end "$end"
  rm -f "$out.headers"
}

selection_tmp="$DOWNLOAD_DIR/selection.tsv.part"
printf 'zip_path\tslot\tmember\ttrajectory\tframe\tspan_start\tspan_end\tcompressed_size\tuncompressed_size\tcrc32\tcandidate_rank\tskipped_dominant\ttop_id\ttop_share_ppm\tdistinct_ids\tfallback\n' > "$selection_tmp"
archives=0
selected=0
fetched_requests=0
skipped_total=0
while IFS=$'\t' read -r -u 3 zip_path env difficulty size_bytes lfs_sha256 _xet_hash; do
  [[ "$zip_path" != "zip_path" ]] || continue
  url="https://huggingface.co/datasets/$HF_REPO/resolve/$REVISION/$zip_path"
  zdir="$DOWNLOAD_DIR/zips/$env/$difficulty"
  mkdir -p "$zdir/members"
  echo "archive $zip_path size=$size_bytes lfs_sha256=$lfs_sha256"

  tail_file="$zdir/tail.bin"
  tail_start=$((size_bytes - TAIL_BYTES))
  if [[ ! -s "$tail_file" ]] || [[ "$(stat -c %s "$tail_file")" != "$TAIL_BYTES" ]] \
    || ! cd_info="$(python3 -I "$PY" tail-info --tail "$tail_file" --zip-size "$size_bytes" 2>/dev/null)"; then
    fetch_range "$url" "$tail_start" "$((size_bytes - 1))" "$tail_file" "$size_bytes" "$lfs_sha256"
    mv "$tail_file.part" "$tail_file"
    fetched_requests=$((fetched_requests + 1))
    cd_info="$(python3 -I "$PY" tail-info --tail "$tail_file" --zip-size "$size_bytes")"
  fi
  read -r cd_offset cd_size cd_entries zip64 <<< "$cd_info"
  echo "  central_directory offset=$cd_offset size=$cd_size entries=$cd_entries zip64=$zip64"

  cd_file="$zdir/cd.bin"
  if [[ ! -s "$cd_file" ]] || [[ "$(stat -c %s "$cd_file")" != "$cd_size" ]] \
    || ! python3 -I "$PY" slots --sources "$SOURCES" --zip-path "$zip_path" --zdir "$zdir" > /dev/null 2>&1; then
    fetch_range "$url" "$cd_offset" "$((cd_offset + cd_size - 1))" "$cd_file" "$size_bytes" "$lfs_sha256"
    mv "$cd_file.part" "$cd_file"
    fetched_requests=$((fetched_requests + 1))
    python3 -I "$PY" slots --sources "$SOURCES" --zip-path "$zip_path" --zdir "$zdir" > /dev/null
  fi

  for ((slot = 0; slot < SLOTS; slot++)); do
    steps=0
    while true; do
      steps=$((steps + 1))
      if ((steps > MAX_STEPS)); then
        echo "FATAL: $zip_path slot $slot did not resolve after $MAX_STEPS steps" >&2
        exit 1
      fi
      action="$(python3 -I "$PY" next --sources "$SOURCES" --zip-path "$zip_path" --zdir "$zdir" --slot "$slot")"
      IFS=$'\t' read -r verb rest <<< "$action"
      if [[ "$verb" == "fetch" ]]; then
        IFS=$'\t' read -r span_start span_end entry_file member <<< "$rest"
        echo "  slot=$slot fetch $member span=$span_start-$span_end bytes=$((span_end - span_start + 1))"
        fetch_range "$url" "$span_start" "$span_end" "$entry_file" "$size_bytes" "$lfs_sha256"
        python3 -I "$PY" check-member --sources "$SOURCES" --zip-path "$zip_path" --zdir "$zdir" \
          --entry "$entry_file.part" --name "$member"
        mv "$entry_file.part" "$entry_file"
        fetched_requests=$((fetched_requests + 1))
      elif [[ "$verb" == "done" ]]; then
        printf '%s\n' "$rest" >> "$selection_tmp"
        IFS=$'\t' read -r _z _s member _t _f _a _b _c _u _crc rank skipped top_id top_ppm ids fallback <<< "$rest"
        echo "  slot=$slot selected $member rank=$rank skipped_dominant=$skipped top_id=$top_id top_share_ppm=$top_ppm ids=$ids fallback=$fallback"
        skipped_total=$((skipped_total + skipped))
        selected=$((selected + 1))
        break
      else
        echo "FATAL: unexpected resolver output: $action" >&2
        exit 1
      fi
    done
  done
  archives=$((archives + 1))
done 3< "$SOURCES"

mv "$selection_tmp" "$DOWNLOAD_DIR/selection.tsv"
if [[ -f "$LOCK" ]]; then
  if cmp -s "$LOCK" "$DOWNLOAD_DIR/selection.tsv"; then
    echo "selection matches $LOCK"
  else
    echo "FATAL: realized selection differs from the recipe lock $LOCK" >&2
    diff "$LOCK" "$DOWNLOAD_DIR/selection.tsv" | head -20 >&2 || true
    exit 1
  fi
fi
expected_archives=$(($(wc -l < "$SOURCES") - 1))
[[ "$archives" = "$expected_archives" && "$selected" = "$((SLOTS * expected_archives))" ]] || {
  echo "FATAL: expected $expected_archives archives / $((SLOTS * expected_archives)) frames, got $archives / $selected" >&2
  exit 1
}
echo "download_summary archives=$archives frames=$selected dominated_candidates_skipped=$skipped_total" \
  "range_requests_this_run=$fetched_requests download_dir_bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
