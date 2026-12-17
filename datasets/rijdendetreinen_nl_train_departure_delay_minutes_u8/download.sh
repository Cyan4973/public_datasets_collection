#!/usr/bin/env bash
# Download all 47 published monthly Rijden de Treinen train-archive files
# services-2023-01.csv.gz .. services-2026-11.csv.gz (1,531,978,839 bytes on
# 2026-12-16) from https://opendata.rijdendetreinen.nl/public/services/ plus
# the train-archive page (license text and column documentation).
# The annual roll-ups (services-2019.csv.gz .. services-2025.csv.gz) are NOT
# fetched: they duplicate the monthly files.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
DATASET_ID="rijdendetreinen_nl_train_departure_delay_minutes_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
CSV_DIR="$DL_DIR/services"
mkdir -p "$LOG_DIR" "$CSV_DIR"

RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

BASE="https://opendata.rijdendetreinen.nl/public/services/"
PAGE_URL="https://www.rijdendetreinen.nl/en/open-data/train-archive"
PINNED="$SCRIPT_DIR/scripts/pinned_files.tsv"
CURL_SMALL=(curl -fsSL --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 300)
CURL_BIG=(curl -fsSL -C - --retry 10 --retry-delay 5 --connect-timeout 30 --speed-limit 1024 --speed-time 120)

# 1. License / documentation page. Must still carry the CC BY 4.0 grant and
#    the column documentation used by build.sh.
"${CURL_SMALL[@]}" -o "$DL_DIR/train-archive.html" "$PAGE_URL"
grep -q 'Creative Commons Attribution 4.0' "$DL_DIR/train-archive.html" \
  || { echo "train-archive page no longer states the Creative Commons Attribution 4.0 license"; exit 1; }
grep -q 'creativecommons.org/licenses/by/4.0/' "$DL_DIR/train-archive.html" \
  || { echo "train-archive page lacks the CC BY 4.0 license URL"; exit 1; }
grep -q 'Departure delay in minutes' "$DL_DIR/train-archive.html" \
  || { echo "train-archive page lacks the 'Departure delay in minutes' column documentation"; exit 1; }

# 2. Monthly files: exact size and ETag pin (the publisher re-issues files,
#    so a changed ETag/size is refused unless ALLOW_REISSUE=1), resumable
#    curl into .part, then rename.
n=0; total=0
while IFS=$'\t' read -r name size etag lastmod sha; do
  [[ "$name" == "file_name" || -z "$name" ]] && continue
  target="$CSV_DIR/$name"
  if [[ -f "$target" && "$(stat -c %s "$target")" == "$size" ]]; then
    echo "present $name ($size bytes)"
  else
    rm -f "$target"
    head_out="$(curl -fsSI --retry 5 --retry-delay 5 --connect-timeout 30 --max-time 60 "$BASE$name" | tr -d '\r')"
    r_size="$(awk -F': ' 'tolower($1)=="content-length"{print $2}' <<<"$head_out" | tail -1)"
    r_etag="$(awk -F': ' 'tolower($1)=="etag"{print $2}' <<<"$head_out" | tail -1 | tr -d '"')"
    if [[ "$r_size" != "$size" || "$r_etag" != "$etag" ]]; then
      echo "remote $name changed since pin: size $r_size (pinned $size), etag $r_etag (pinned $etag)"
      if [[ "${ALLOW_REISSUE:-0}" != "1" ]]; then
        echo "Refusing (publisher re-issued the file). Rerun with ALLOW_REISSUE=1 only after updating scripts/pinned_files.tsv and the manifest."
        exit 1
      fi
      rm -f "$target.part"
    fi
    "${CURL_BIG[@]}" -o "$target.part" "$BASE$name"
    got="$(stat -c %s "$target.part")"
    if [[ "$got" != "$size" && "${ALLOW_REISSUE:-0}" != "1" ]]; then
      echo "size mismatch for $name: got $got expected $size"; rm -f "$target.part"; exit 1
    fi
    mv "$target.part" "$target"
    echo "[$(date -Is)] fetched $name ($got bytes)"
  fi
  n=$((n + 1)); total=$((total + size))
done < "$PINNED"
echo "files_present=$n pinned_bytes=$total"
[[ "$n" == "47" ]] || { echo "expected 47 monthly files, have $n"; exit 1; }

# 3. Semantic validation: full gzip decode, exact 20-column header, every row
#    20 fields, service dates inside the file's month, departure delays are
#    integers, row-count floor; sha256 inventory (checked against the pin when
#    the pin carries a sha256).
python3 -I "$SCRIPT_DIR/scripts/validate_download.py" "$DL_DIR" "$PINNED"

echo "[$(date -Is)] download done dataset=$DATASET_ID"
