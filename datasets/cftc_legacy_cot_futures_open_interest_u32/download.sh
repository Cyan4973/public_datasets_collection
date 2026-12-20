#!/usr/bin/env bash
# Fetch the 28 size- and SHA-256-pinned CFTC legacy futures-only COT annual zips (1998-2025).
# 1986-1997 are excluded: CFTC reported grain positions in thousand bushels before 1998.
# 2026 (still being published weekly) and the overlapping deacot1986_2016.zip
# are deliberately excluded.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cftc_legacy_cot_futures_open_interest_u32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-cftc-cot-download/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

OBSERVED="$DOWNLOAD_DIR/observed_sha256.tsv"
printf 'year\tfilename\tsize_bytes\tsha256\n' > "$OBSERVED.tmp"

count=0
total=0
while IFS=$'\t' read -r year filename size_bytes last_modified expected_sha256 url; do
  [[ "$year" != "year" ]] || continue
  if [[ ! "$expected_sha256" =~ ^[0-9a-f]{64}$ ]]; then
    echo "missing sha256 pin for year=$year in sources.tsv" >&2
    exit 1
  fi
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit year=$year bytes=$size_bytes"
  else
    rm -f "$target"
    part="$target.part"
    if [[ -s "$part" && "$(stat -c %s "$part")" -gt "$size_bytes" ]]; then
      rm -f "$part"
    fi
    if [[ ! -s "$part" || "$(stat -c %s "$part")" != "$size_bytes" ]]; then
      echo "fetch year=$year bytes=$size_bytes url=$url"
      curl --fail --location --silent --show-error --globoff \
        -C - --retry 10 --retry-delay 5 --retry-all-errors \
        --speed-limit 1024 --speed-time 120 --max-filesize 50000000 \
        --user-agent "$UA" --output "$part" "$url"
    fi
    mv "$part" "$target"
  fi
  actual_size="$(stat -c %s "$target")"
  if [[ "$actual_size" != "$size_bytes" ]]; then
    echo "size mismatch year=$year expected=$size_bytes actual=$actual_size (upstream republished? last pinned Last-Modified: $last_modified)" >&2
    exit 1
  fi
  actual_sha256="$(sha256sum "$target" | awk '{print $1}')"
  if [[ "$actual_sha256" != "$expected_sha256" ]]; then
    echo "sha256 mismatch year=$year expected=$expected_sha256 actual=$actual_sha256" >&2
    exit 1
  fi
  # Semantic validation: single annual.txt member, CRC ok, 129-column header with
  # the required columns, >= 1000 rows, every emitted cell a non-negative integer,
  # every report date inside the file's year.
  python3 -I "$RECIPE_DIR/scripts/cftc_cot.py" check-zip "$target" "$year"
  printf '%s\t%s\t%s\t%s\n' "$year" "$filename" "$actual_size" "$actual_sha256" >> "$OBSERVED.tmp"
  count=$((count + 1))
  total=$((total + actual_size))
done < "$RECIPE_DIR/sources.tsv"

mv "$OBSERVED.tmp" "$OBSERVED"
[[ "$count" = 28 ]] || { echo "unexpected file count: $count" >&2; exit 1; }
[[ "$total" = 36399593 ]] || { echo "unexpected total bytes: $total" >&2; exit 1; }
# Remove out-of-scope annual zips left by earlier recipe revisions (1986-1997),
# so the download directory holds exactly the declared resources.
for f in "$DOWNLOAD_DIR"/deacot*.zip "$DOWNLOAD_DIR"/deacot*.zip.part; do
  [[ -e "$f" ]] || continue
  if ! awk -F'\t' -v n="$(basename "${f%.part}")" 'NR > 1 && $2 == n {found=1} END {exit !found}' "$RECIPE_DIR/sources.tsv"; then
    echo "prune undeclared $(basename "$f")"
    rm -f "$f"
  fi
done
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$total observed=$OBSERVED"
