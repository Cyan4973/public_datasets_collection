#!/usr/bin/env bash
# Fetch the two original Pappalardo et al. (2019) figshare archives (events.zip,
# matches.zip) as mirrored byte-for-byte in koenvo/wyscout-soccer-match-event-dataset
# at pinned commit ebc4c54c1093c420a81ce442c69e4186fab33bb4 (figshare returns 403 here).
# Each file is pinned by size and git blob SHA-1, then its zip members are
# checked against pinned names, sizes and CRC-32s, with a full CRC pass.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="wyscout_pappalardo2019_match_event_start_x_pct_u8"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-wyscout-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

git_blob_sha1() {
  local file="$1" size
  size="$(stat -c %s "$file")"
  { printf 'blob %s\0' "$size"; cat "$file"; } | sha1sum | awk '{print $1}'
}

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'resource_id\tfilename\tsize_bytes\tgit_blob_sha1\tsha256\turl\n' > "$plan.tmp"

count=0
total=0
while IFS=$'\t' read -r rid filename size_bytes blob_sha1 url; do
  [[ "$rid" != "resource_id" ]] || continue
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" ]] && [[ "$(stat -c %s "$target")" = "$size_bytes" ]] \
    && [[ "$(git_blob_sha1 "$target")" = "$blob_sha1" ]]; then
    echo "cache_hit file=$filename bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [[ -f "$part" ]] && (( $(stat -c %s "$part") > size_bytes )); then
      echo "oversized partial, restarting file=$filename"
      rm -f "$part"
    fi
    if [[ ! -f "$part" ]] || (( $(stat -c %s "$part") < size_bytes )); then
      echo "fetch file=$filename bytes=$size_bytes url=$url"
      curl --globoff --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    actual_size="$(stat -c %s "$part")"
    if [[ "$actual_size" != "$size_bytes" ]]; then
      echo "size mismatch file=$filename expected=$size_bytes actual=$actual_size" >&2
      exit 1
    fi
    actual_blob="$(git_blob_sha1 "$part")"
    if [[ "$actual_blob" != "$blob_sha1" ]]; then
      echo "git blob SHA-1 mismatch file=$filename expected=$blob_sha1 actual=$actual_blob" >&2
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$target"
    echo "fetched file=$filename bytes=$actual_size blob_sha1=$actual_blob"
  fi
  sha256="$(sha256sum "$target" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$rid" "$filename" "$size_bytes" "$blob_sha1" "$sha256" "$url" >> "$plan.tmp"
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"
mv "$plan.tmp" "$plan"

if [[ "$count" != 2 || "$total" != 77968510 ]]; then
  echo "unexpected resource set: count=$count bytes=$total" >&2
  exit 1
fi

# Semantic validation: pinned zip member names, sizes, CRC-32s, full CRC pass.
python3 -I "$RECIPE_DIR/scripts/wyscout_events.py" check-download \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
