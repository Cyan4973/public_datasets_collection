#!/usr/bin/env bash
# Fetch the 28 pinned JMA yearly hypocenter catalog zips (h199710, h1998..h2024)
# and validate them semantically. Network I/O is curl only.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="jma_hypocenter_catalog_magnitude_tenths_i8"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-jma-hypocenter/1.0"
EXPECTED_FILES=28
EXPECTED_BYTES=133409354

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

plan="$DOWNLOAD_DIR/download_plan.tsv"
printf 'file_id\tfilename\tsize_bytes\tsha256\turl\n' > "$plan.tmp"

count=0
bytes=0
# Tab is an IFS-whitespace char, so bash would collapse empty fields (e.g. an
# unpinned sha256); translate to the non-whitespace unit separator 0x1F first.
while IFS=$'\x1f' read -r file_id filename size_bytes member_name member_crc32 member_size record_count sha256 last_modified url; do
  [[ "$file_id" != "file_id" ]] || continue
  target="$DOWNLOAD_DIR/$filename"
  if [[ -s "$target" && "$(stat -c %s "$target")" = "$size_bytes" ]]; then
    echo "cache_hit file=$filename bytes=$size_bytes"
  else
    rm -f "$target"
    echo "fetch file=$filename bytes=$size_bytes url=$url"
    curl --fail --silent --show-error --location --globoff \
      -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" --output "$target.part" "$url"
    mv "$target.part" "$target"
  fi
  actual="$(stat -c %s "$target")"
  if [[ "$actual" != "$size_bytes" ]]; then
    echo "FATAL: size mismatch file=$filename expected=$size_bytes actual=$actual (upstream revised?)" >&2
    exit 1
  fi
  head4="$(head -c 4 "$target" | od -An -tx1 | tr -d ' \n')"
  if [[ "$head4" != "504b0304" ]]; then
    echo "FATAL: $filename is not a ZIP archive (magic=$head4)" >&2
    exit 1
  fi
  actual_sha="$(sha256sum "$target" | awk '{print $1}')"
  if [[ -n "$sha256" && "$actual_sha" != "$sha256" ]]; then
    echo "FATAL: SHA-256 mismatch file=$filename expected=$sha256 actual=$actual_sha" >&2
    exit 1
  fi
  printf '%s\t%s\t%s\t%s\t%s\n' "$file_id" "$filename" "$actual" "$actual_sha" "$url" >> "$plan.tmp"
  count=$((count + 1))
  bytes=$((bytes + actual))
done < <(tr '\t' '\037' < "$RECIPE_DIR/sources.tsv")
mv "$plan.tmp" "$plan"

[[ "$count" = "$EXPECTED_FILES" ]] || { echo "FATAL: file count $count != $EXPECTED_FILES" >&2; exit 1; }
[[ "$bytes" = "$EXPECTED_BYTES" ]] || { echo "FATAL: total bytes $bytes != $EXPECTED_BYTES" >&2; exit 1; }

# Semantic validation: single pinned member, pinned CRC-32 and size, 96-char
# LF records, known headers, in-period dates, every magnitude field decodable.
python3 -I "$RECIPE_DIR/scripts/jma_hypo.py" validate \
  --repo-root "$REPO_ROOT" --data-dir "$DATA_DIR" --sources "$RECIPE_DIR/sources.tsv"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
