#!/usr/bin/env bash
# Fetch the 3 pinned Edged-USLAM DAVIS346 ROS bags (bags.tsv) from the Hugging
# Face dataset sebnem-byte/drone-navigation-event-camera at the pinned
# revision, plus the HF API listing and the dataset card (license provenance).
#
# Resumable and stall-bounded (curl -C - with --speed-limit/--speed-time, no
# hard --max-time on payloads). Each bag lands in <bag_id>.bag.part and is
# renamed only after exact size, SHA-256 == pinned LFS oid, '#ROSBAG V2.0'
# magic, pinned bag header (index_pos / conn_count / chunk_count), a parsable
# index section with exactly one /dvs/events dvs_msgs/EventArray connection
# carrying the pinned message count, and compression=none on every chunk
# (scripts/validate_download.py).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_edged_uslam_davis346_event_timestamps_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BAGS="$RECIPE_DIR/bags.tsv"
VALIDATE="$RECIPE_DIR/scripts/validate_download.py"
REPO="sebnem-byte/drone-navigation-event-camera"
REV="23fc89c1e188593675b5624dd2bd2e6f7de71811"
BASE_URL="https://huggingface.co/datasets/$REPO/resolve/$REV"
API_URL="https://huggingface.co/api/datasets/$REPO/revision/$REV?blobs=true"
UA="openzl-public-datasets-edged-uslam/1.0"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID revision=$REV"

python3 -I "$VALIDATE" inventory "$BAGS"

# Liveness: one-byte range GET on the first pinned bag (follows the HF CDN redirect).
first_path="$(awk -F'\t' 'NR==2 {print $2}' "$BAGS")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -A "$UA" -r 0-0 -o /dev/null "$BASE_URL/$first_path"
echo "liveness=ok path=$first_path"

# Provenance (small, fatal on mismatch): the HF API listing at the pinned
# revision (sha, cardData.license, per-file size + LFS sha256) and the dataset
# card whose YAML front matter carries 'license: cc-by-4.0'.
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$DOWNLOAD_DIR/hf_api_revision.json.part" "$API_URL"
mv "$DOWNLOAD_DIR/hf_api_revision.json.part" "$DOWNLOAD_DIR/hf_api_revision.json"
python3 -I "$VALIDATE" api "$BAGS" "$DOWNLOAD_DIR/hf_api_revision.json" "$REV"
curl -fsSL --retry 5 --retry-delay 5 --max-time 120 -A "$UA" -o "$DOWNLOAD_DIR/dataset_card_README.md.part" "$BASE_URL/README.md"
mv "$DOWNLOAD_DIR/dataset_card_README.md.part" "$DOWNLOAD_DIR/dataset_card_README.md"
python3 -I "$VALIDATE" card "$DOWNLOAD_DIR/dataset_card_README.md"

fetched=0
cached=0
while IFS=$'\t' read -r bag_id repo_path bytes sha index_pos conn_count chunk_count event_msgs condition <&3; do
  [[ "$bag_id" == "bag_id" ]] && continue
  target="$DOWNLOAD_DIR/$bag_id.bag"
  if [[ -f "$target" && "${FORCE_DOWNLOAD:-0}" != "1" ]]; then
    if python3 -I "$VALIDATE" file "$BAGS" "$bag_id" "$target"; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $target failed validation; refetching"
  fi
  rm -f "$target"
  part="$target.part"
  if [[ -f "$part" ]] && (( $(stat -c %s "$part") > bytes )); then
    echo "discarding oversized partial $part"
    rm -f "$part"
  fi
  echo "fetch bag=$bag_id bytes=$bytes path=$repo_path"
  attempt=0
  until [[ -f "$part" && "$(stat -c %s "$part")" -eq "$bytes" ]] || curl -fL -C - --no-progress-meter --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize $((bytes + 1)) \
      -A "$UA" -o "$part" "$BASE_URL/$repo_path"; do
    attempt=$((attempt + 1))
    if (( attempt >= 5 )); then
      echo "FATAL: curl failed repeatedly for $repo_path" >&2
      exit 1
    fi
    echo "retrying (resume) $repo_path attempt=$attempt"
    sleep 15
  done
  if ! python3 -I "$VALIDATE" file "$BAGS" "$bag_id" "$part"; then
    echo "FATAL: downloaded payload failed validation; removing $part" >&2
    rm -f "$part"
    exit 1
  fi
  mv "$part" "$target"
  fetched=$((fetched + 1))
done 3< "$BAGS"
echo "fetched=$fetched cached=$cached"

python3 -I "$VALIDATE" summary "$BAGS" "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
