#!/usr/bin/env bash
# Download the pinned HAI 21.03 / 22.04 / 23.05 CSV recordings (commit
# 2a814cebc9a66b06c9e5cd545e2d72e65d383737 of github.com/icsdataset/hai) plus
# the README carrying the license text. Every file is validated against the
# pinned size and either the Git LFS pointer sha256 (22.04, 23.05) or the git
# blob sha1 (21.03 .csv.gz, README.md), then checked semantically (CSV header
# with the expected tag columns, gzip integrity, license section present).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="nsr_hai_ics_hil_testbed_process_tags_f32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-hai-download/1.0"
EXPECTED_FILES=25
EXPECTED_BYTES=1635908006

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

git_blob_sha1() {
  python3 -I - "$1" <<'PY'
import hashlib, os, sys
p = sys.argv[1]
h = hashlib.sha1(b"blob %d\0" % os.path.getsize(p))
with open(p, "rb") as f:
    for chunk in iter(lambda: f.read(1 << 20), b""):
        h.update(chunk)
print(h.hexdigest())
PY
}

check_hash() { # file kind expected
  local actual
  case "$2" in
    lfs_sha256) actual="$(sha256sum "$1" | awk '{print $1}')" ;;
    git_blob_sha1) actual="$(git_blob_sha1 "$1")" ;;
    *) echo "unknown hash kind $2" >&2; return 1 ;;
  esac
  [[ "$actual" == "$3" ]]
}

check_semantics() { # file path series
  local file="$1" path="$2" series="$3" header
  case "$path" in
    README.md)
      grep -q 'Creative Commons Attribution-ShareAlike License (CC BY-SA 4.0)' "$file" || {
        echo "README license section missing" >&2; return 1; }
      return 0 ;;
    *.csv.gz)
      gzip -t "$file" || { echo "gzip integrity failure $path" >&2; return 1; }
      header="$(read_header "$file")" ;;
    *.csv)
      header="$(read_header "$file")" ;;
  esac
  case "$header" in
    time,*|timestamp,*) ;;
    *) echo "unexpected CSV header start in $path: ${header:0:60}" >&2; return 1 ;;
  esac
  # Pipe-free membership test (pipefail + early-exiting readers => SIGPIPE 141).
  local tag
  for tag in ${series//,/ }; do
    [[ ",$header," == *",$tag,"* ]] || {
      echo "tag $tag missing from header of $path" >&2; return 1; }
  done
}

read_header() { # file -> first line (CR stripped), gzip-aware, no pipes
  python3 -I - "$1" <<'PY'
import gzip, sys
p = sys.argv[1]
opener = gzip.open if p.endswith(".gz") else open
with opener(p, "rb") as f:
    line = f.readline(1 << 20)
print(line.decode("utf-8", "replace").rstrip("\r\n").lstrip("\ufeff"))
PY
}

count=0
bytes=0
while IFS=$'\t' read -r version path url size_bytes hash_kind hash_value series; do
  [[ "$version" != "version" ]] || continue
  target="$DOWNLOAD_DIR/$path"
  mkdir -p "$(dirname "$target")"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size_bytes" ]]; then
    echo "cache_hit $path bytes=$size_bytes"
  else
    rm -f "$target"
    if [[ -f "$target.part" && "$(stat -c %s "$target.part")" == "$size_bytes" ]]; then
      echo "complete_part $path bytes=$size_bytes"
    else
      echo "fetch $path bytes=$size_bytes url=$url"
      curl --globoff --fail --location --silent --show-error \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 \
        --user-agent "$UA" --output "$target.part" "$url"
    fi
    actual_size="$(stat -c %s "$target.part")"
    if [[ "$actual_size" != "$size_bytes" ]]; then
      echo "size mismatch $path expected=$size_bytes actual=$actual_size" >&2
      [[ "$actual_size" -gt "$size_bytes" ]] && rm -f "$target.part"
      exit 1
    fi
    mv "$target.part" "$target"
  fi
  if ! check_hash "$target" "$hash_kind" "$hash_value"; then
    echo "$hash_kind mismatch $path; removing" >&2
    rm -f "$target"
    exit 1
  fi
  check_semantics "$target" "$path" "$series"
  echo "ok $path $hash_kind=$hash_value"
  count=$((count + 1))
  bytes=$((bytes + size_bytes))
done < "$RECIPE_DIR/sources.tsv"

[[ "$count" == "$EXPECTED_FILES" ]] || { echo "unexpected file count $count" >&2; exit 1; }
[[ "$bytes" == "$EXPECTED_BYTES" ]] || { echo "unexpected byte total $bytes" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
