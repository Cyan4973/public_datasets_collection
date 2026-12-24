#!/usr/bin/env bash
# Range-fetch, from the 65 pinned 200x Microptic SCA CASA clips of the HSMV
# dataset (Hugging Face DFL-KamLab, pinned revision), exactly two uncompressed
# 8-bit frames per clip (frames 225 and 675 of 900), plus the small metadata
# needed to prove what they are: the dataset card (license), each clip's JSON
# sidecar, its 8 KiB AVI header and its idx1 tail (~14.8 KB).
# Whole clips (1,179,674,112 bytes each, 76.7 GB for the 65) are never fetched.
# Every range response must come through the HF LFS redirect for the pinned
# object (x-linked-etag == pinned LFS sha256, x-linked-size == file size) and
# report Content-Range START-END/1179674112.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_dfl_hsmv_sca_casa_sperm_microscopy_frames_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
REPO="DFL-KamLab/HSMV_A-Dataset-of-Human-Sperm-Microscopy-Videos"
REV="25ad3109b14619cd526cffa5f139747b9ebc9e22"
RES="https://huggingface.co/datasets/$REPO/resolve/$REV"
FILE_SIZE=1179674112
HEADER_END=8191
USER_AGENT="openzl-public-datasets-hsmv-casa-frames/1.0"

mkdir -p "$DOWNLOAD_DIR/clips" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

export PYTHONDONTWRITEBYTECODE=1
TOOL=(python3 -I -B "$RECIPE_DIR/scripts/hsmv_avi.py")
python3 -I -B "$RECIPE_DIR/scripts/selftest.py"

die() { echo "ERROR: $*" >&2; exit 1; }

# fetch_small URL OUTPUT MAX_BYTES  (small non-LFS files: card, sidecars)
fetch_small() {
  local url="$1" output="$2" cap="$3"
  mkdir -p "$(dirname "$output")"
  rm -f "$output.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize "$cap" \
    --user-agent "$USER_AGENT" --output "$output.part" "$url" < /dev/null
  mv "$output.part" "$output"
}

# fetch_range PATH LFS_SHA256 START END OUTPUT
# One exact byte range of a pinned LFS object. The resolve URL 302-redirects
# to the HF CDN; the redirect hop must carry x-linked-etag = the pinned LFS
# sha256 and x-linked-size = FILE_SIZE, the final 206 must carry
# Content-Range bytes START-END/FILE_SIZE. Complete files are kept on re-runs.
fetch_range() {
  local path="$1" lfs="$2" start="$3" end="$4" output="$5"
  local expected=$((end - start + 1))
  if [ -f "$output" ] && [ "$(stat -c %s "$output")" = "$expected" ]; then
    return 0
  fi
  mkdir -p "$(dirname "$output")"
  local attempt=0
  while :; do
    attempt=$((attempt + 1))
    rm -f "$output.part" "$output.hdr"
    if curl --fail --silent --show-error --location \
        --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
        --user-agent "$USER_AGENT" --range "$start-$end" \
        --dump-header "$output.hdr" --output "$output.part" "$RES/$path" < /dev/null; then
      break
    fi
    [ "$attempt" -lt 4 ] || die "range $start-$end of $path failed after $attempt attempts"
    echo "retry range start=$start attempt=$attempt"
    sleep 10
  done
  local linked_etag linked_size content_range size
  linked_etag="$(tr -d '\r"' < "$output.hdr" | grep -i '^x-linked-etag:' | tail -n 1 | cut -d' ' -f2- || true)"
  linked_size="$(tr -d '\r' < "$output.hdr" | grep -i '^x-linked-size:' | tail -n 1 | cut -d' ' -f2- || true)"
  content_range="$(tr -d '\r' < "$output.hdr" | grep -i '^content-range:' | tail -n 1 | cut -d' ' -f2- || true)"
  size="$(stat -c %s "$output.part")"
  if [ "$linked_etag" != "$lfs" ] || [ "$linked_size" != "$FILE_SIZE" ]; then
    rm -f "$output.part"
    die "$path: x-linked-etag '$linked_etag' / size '$linked_size' != pinned $lfs / $FILE_SIZE"
  fi
  if [ "$content_range" != "bytes $start-$end/$FILE_SIZE" ] || [ "$size" != "$expected" ]; then
    rm -f "$output.part"
    die "$path: Content-Range '$content_range' size $size (want bytes $start-$end/$FILE_SIZE)"
  fi
  mv "$output.part" "$output"
  rm -f "$output.hdr"
  echo "range_fetched clip=${path##*/} start=$start end=$end bytes=$expected sha256=$(sha256sum "$output" | cut -d' ' -f1)"
}

# 1. License evidence: the dataset card at the pinned revision.
fetch_small "$RES/README.md" "$DOWNLOAD_DIR/dataset_card_README.md" 1000000
head -n 12 "$DOWNLOAD_DIR/dataset_card_README.md" | grep -qx 'license: cc-by-4.0' \
  || die "dataset card front matter does not declare license: cc-by-4.0"
echo "license ok: cc-by-4.0 (dataset card front matter, revision $REV)"

# 2. Per clip: sidecar, AVI header range, idx1 tail range (from pinned idx1_pos).
n_clips=0
while IFS=$'\t' read -r clip_id path lfs size _subj _ses _run _type _dil _date _first idx1_pos _rest; do
  [ "$clip_id" != "clip_id" ] || continue
  [ "$size" = "$FILE_SIZE" ] || die "$clip_id: pinned size $size"
  cdir="$DOWNLOAD_DIR/clips/$clip_id"
  [ -s "$cdir/sidecar.json" ] || fetch_small "$RES/${path%_video.avi}_video.json" "$cdir/sidecar.json" 100000
  fetch_range "$path" "$lfs" 0 "$HEADER_END" "$cdir/header.bin"
  fetch_range "$path" "$lfs" "$idx1_pos" "$((FILE_SIZE - 1))" "$cdir/idx1.bin"
  n_clips=$((n_clips + 1))
done < "$RECIPE_DIR/clips.tsv"
echo "clip metadata fetched clips=$n_clips"

# 3. Parse every header + idx1 and re-derive the frame ranges (fatal on any
#    layout/sidecar mismatch with clips.tsv).
"${TOOL[@]}" plan --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

# 4. One exact range per kept frame: 8-byte '00db' chunk header + 1,310,720 bytes.
n=0
while IFS=$'\t' read -r clip_id _frame start end path local_path; do
  [ "$clip_id" != "clip_id" ] || continue
  lfs="$(awk -F'\t' -v c="$clip_id" '$1==c{print $3}' "$RECIPE_DIR/clips.tsv")"
  fetch_range "$path" "$lfs" "$start" "$end" "$DOWNLOAD_DIR/$local_path"
  n=$((n + 1))
done < "$DOWNLOAD_DIR/frame_ranges.tsv"
echo "frame ranges fetched=$n"

# 5. Semantic validation: chunk header, SHA-256 vs pins (when pinned),
#    degeneracy rule; per-frame SHA-256 recorded in inventory.tsv.
"${TOOL[@]}" inventory --download-dir "$DOWNLOAD_DIR" --recipe-dir "$RECIPE_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
