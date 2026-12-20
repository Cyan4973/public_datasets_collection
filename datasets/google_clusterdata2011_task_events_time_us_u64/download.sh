#!/usr/bin/env bash
# Download the pinned Google cluster trace clusterdata-2011-2 task_events parts
# 5, 15, ..., 495 of 500 (sha256-pinned from the bucket's SHA256SUM, md5 and
# size cross-checked against the GCS JSON listing), plus the license page,
# schema.csv, README and SHA256SUM. Network I/O is curl only; Python only
# parses what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="google_clusterdata2011_task_events_time_us_u64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-google-clusterdata2011/1.0"

BUCKET="clusterdata-2011-2"
BASE="https://storage.googleapis.com/$BUCKET"
LISTING_API="https://storage.googleapis.com/storage/v1/b/$BUCKET/o?prefix=task_events/&maxResults=1000&fields=items(name,size,md5Hash),nextPageToken"
LICENSE_URL="https://raw.githubusercontent.com/google/cluster-data/master/ClusterData2011_2.md"

source "$RECIPE_DIR/scripts/inputs.sh"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT parts=${#PARTS[@]}"

sha_ok() {  # path bytes sha256
  [[ -f "$1" ]] && [[ "$(stat -c %s "$1")" == "$2" ]] \
    && printf '%s  %s\n' "$3" "$1" | sha256sum --check --status
}

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --user-agent "$UA" "$@" --output "$out.part" "$url" || return 1
  [[ -s "$out.part" ]] || return 1
  mv "$out.part" "$out" || return 1
}

# 1. License page of the trace (content-checked, not hash-pinned).
license_file="$DOWNLOAD_DIR/ClusterData2011_2.md"
small_get "$LICENSE_URL" "$license_file" --max-filesize 200000
if ! grep -q "The data and trace documentation are made available under the" "$license_file" \
    || ! grep -q "creativecommons.org/licenses/by/4.0" "$license_file" \
    || ! grep -q "clusterdata-2011-2" "$license_file"; then
  echo "FATAL: ClusterData2011_2.md no longer states the CC-BY 4.0 grant for clusterdata-2011-2" >&2
  exit 1
fi
echo "license_validation=ok CC-BY-4.0 bytes=$(stat -c %s "$license_file")"

# 2. Bucket metadata files (pinned).
for spec in "${SMALL_FILES[@]}"; do
  IFS='|' read -r name size sha <<< "$spec"
  target="$DOWNLOAD_DIR/$name"
  if ! sha_ok "$target" "$size" "$sha"; then
    small_get "$BASE/$name" "$target" --max-filesize 1000000
    sha_ok "$target" "$size" "$sha" || { echo "FATAL: $name size/sha256 mismatch" >&2; exit 1; }
  fi
  echo "file_validation=ok $name bytes=$size"
done
grep -qx "task_events/part-?????-of-?????.csv.gz,1,time,INTEGER,YES" "$DOWNLOAD_DIR/schema.csv" \
  || { echo "FATAL: schema.csv lacks task_events field 1 'time' INTEGER mandatory" >&2; exit 1; }
[[ "$(grep -c '^task_events/' "$DOWNLOAD_DIR/schema.csv")" == 13 ]] \
  || { echo "FATAL: schema.csv does not declare exactly 13 task_events fields" >&2; exit 1; }
for spec in "${PARTS[@]}"; do
  IFS='|' read -r name size sha _ <<< "$spec"
  grep -qx "$sha \*task_events/$name" "$DOWNLOAD_DIR/SHA256SUM" \
    || { echo "FATAL: bucket SHA256SUM does not list $sha for task_events/$name" >&2; exit 1; }
done
echo "schema_and_checksum_list_validation=ok"

# 3. GCS JSON listing (best effort; the sha256 pins are authoritative).
listing="$DOWNLOAD_DIR/task_events_listing.json"
if small_get "$LISTING_API" "$listing" --max-filesize 5000000; then
  python3 -I - "$listing" "${PARTS[@]}" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
if data.get("nextPageToken"):
    raise SystemExit("listing unexpectedly paginated")
items = {i["name"]: i for i in data.get("items", [])}
if len(items) != 500:
    raise SystemExit(f"expected 500 task_events parts, listing has {len(items)}")
for spec in sys.argv[2:]:
    name, size, _sha, md5 = spec.split("|")
    item = items.get(f"task_events/{name}")
    if item is None:
        raise SystemExit(f"listing lacks task_events/{name}")
    if int(item["size"]) != int(size) or item.get("md5Hash") != md5:
        raise SystemExit(f"listing size/md5 changed for {name}: {item}")
print(f"listing_validation=ok parts={len(items)}")
PY
else
  echo "WARN: GCS JSON listing unavailable; relying on pinned sizes and sha256"
fi

# Semantic check of a part head: 13 fields, decimal time inside the part's
# fixed trace-time slice.
head_check() {  # path part_index -> prints first time (us)
  python3 -I - "$1" "$2" "$TRACE_START_US" "$SLICE_US" <<'PY'
import sys
import zlib

path, k, t0, slice_us = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
with open(path, "rb") as handle:
    raw = handle.read(1 << 18)
text = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
lines = text.split(b"\n")[:-1]
if len(lines) < 100:
    raise SystemExit(f"{path}: fewer than 100 rows in the first 256 KiB")
lo, hi = t0 + k * slice_us, t0 + (k + 1) * slice_us
for line in lines[:100]:
    fields = line.split(b",")
    if len(fields) != 13 or not fields[0].isdigit():
        raise SystemExit(f"unexpected task_events row: {line[:160]!r}")
    t = int(fields[0])
    if not lo <= t < hi:
        raise SystemExit(f"time {t} outside part {k} slice [{lo}, {hi})")
print(int(lines[0].split(b",")[0]))
PY
}

# 4. task_events parts: resumable .part with stall detection, sha256 check,
#    head semantic check.
for spec in "${PARTS[@]}"; do
  IFS='|' read -r name size sha _md5 <<< "$spec"
  target="$DOWNLOAD_DIR/$name"
  k=$((10#${name:5:5}))
  if sha_ok "$target" "$size" "$sha"; then
    echo "cache_hit $name"
  else
    rm -f "$target"
    attempt=0
    while :; do
      if [[ -f "$target.part" ]] && [[ "$(stat -c %s "$target.part")" -ge "$size" ]]; then
        if sha_ok "$target.part" "$size" "$sha"; then
          break
        fi
        echo "discarding full-size or oversized .part with wrong sha256: $name"
        rm -f "$target.part"
      fi
      attempt=$((attempt + 1))
      if (( attempt > 20 )); then
        echo "FATAL: giving up on $name after 20 attempts" >&2
        exit 1
      fi
      echo "[$(date -Is)] fetch attempt=$attempt $name have=$(stat -c %s "$target.part" 2>/dev/null || echo 0)/$size"
      curl --fail --silent --show-error --location \
        --continue-at - --retry 10 --retry-delay 5 --retry-all-errors \
        --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$BASE/task_events/$name" \
        || { echo "curl exit $? for $name; retrying"; sleep 10; }
    done
    mv "$target.part" "$target"
  fi
  sha_ok "$target" "$size" "$sha" || { echo "FATAL: sha256 mismatch for $name" >&2; exit 1; }
  got="$(head_check "$target" "$k")"
  echo "file_validation=ok $name bytes=$size sha256=$sha first_time_us=$got"
done

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
