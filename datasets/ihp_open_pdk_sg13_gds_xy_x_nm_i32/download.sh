#!/usr/bin/env bash
# Download the 117 pinned SG13G2 GDSII blobs (+ LICENSE, README.md) listed in
# sources.tsv from raw.githubusercontent.com at commit e73adb40, verifying
# each file's byte size, git blob SHA-1 and (for .gds) the GDSII HEADER magic.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="ihp_open_pdk_sg13_gds_xy_x_nm_i32"
DOWNLOAD_DIR="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
SOURCE_DIR="$DOWNLOAD_DIR/repo"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
UA="openzl-public-datasets-ihp-pdk-download/1.0"
EXPECTED_FILES=119
EXPECTED_BYTES=146752884

mkdir -p "$SOURCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

git_blob_sha1() {
  { printf 'blob %d\0' "$(stat -c %s "$1")"; cat "$1"; } | sha1sum | awk '{print $1}'
}

count=0
total=0
while IFS=$'\t' read -r kind path size_bytes blob_sha url; do
  [[ "$kind" != "kind" ]] || continue
  case "$path" in
    *..*|/*) echo "unsafe path in sources.tsv: $path" >&2; exit 1 ;;
  esac
  target="$SOURCE_DIR/$path"
  mkdir -p "$(dirname "$target")"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]] \
     && [[ "$(git_blob_sha1 "$target")" = "$blob_sha" ]]; then
    echo "cache_hit bytes=$size_bytes path=$path"
  else
    rm -f "$target"
    if [[ -s "$target.part" && "$(stat -c %s "$target.part")" -gt "$size_bytes" ]]; then
      rm -f "$target.part"
    fi
    echo "fetch bytes=$size_bytes path=$path"
    [[ -s "$target.part" && "$(stat -c %s "$target.part")" = "$size_bytes" ]] || \
    curl --globoff --fail --silent --show-error --location -C - \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize 100000000 --user-agent "$UA" \
      --output "$target.part" "$url"
    actual="$(stat -c %s "$target.part")"
    if [[ "$actual" != "$size_bytes" ]]; then
      echo "size mismatch path=$path expected=$size_bytes actual=$actual" >&2
      exit 1
    fi
    actual_sha="$(git_blob_sha1 "$target.part")"
    if [[ "$actual_sha" != "$blob_sha" ]]; then
      rm -f "$target.part"
      echo "git blob SHA-1 mismatch path=$path expected=$blob_sha actual=$actual_sha" >&2
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  if [[ "$kind" = "gds" ]]; then
    # GDSII stream must start with a HEADER record: length 6, type 0x00, dtype 0x02.
    magic="$(head -c 4 "$target" | od -An -tx1 | tr -d ' \n')"
    if [[ "$magic" != "00060002" ]]; then
      echo "not a GDSII stream (header=$magic) path=$path" >&2
      exit 1
    fi
  elif [[ "$path" = "LICENSE" ]]; then
    grep -q "Apache License" "$target" || { echo "LICENSE is not Apache" >&2; exit 1; }
  fi
  count=$((count + 1))
  total=$((total + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

if [[ "$count" != "$EXPECTED_FILES" || "$total" != "$EXPECTED_BYTES" ]]; then
  echo "unexpected totals files=$count bytes=$total (expected $EXPECTED_FILES / $EXPECTED_BYTES)" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total"
