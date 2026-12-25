#!/usr/bin/env bash
# Fetch the EMPIAR-10972 entry record, the EMPIAR FAQ licence page, the 1024-byte
# MRC header of each of the 4 selected U2OS cryo-SXT tomograms, and 120 pinned
# whole 946x946 XY sections (894,916 bytes each, about 107 MB in total) by HTTP
# byte-range requests. Whole tomograms (338-544 MB each) are never downloaded.
#
# ftp.ebi.ac.uk answers bursts of 503/502 and truncated transfers, so every
# request uses curl retries plus an outer retry loop, must answer 206 with the
# exact requested length (--max-filesize also aborts a 200 whole-file answer),
# and every section is size-checked (and SHA-256-checked once pinned).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="empiar_10972_b24_cryosxt_tomogram_slices_i8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PY=(python3 -I -B "$RECIPE_DIR/scripts/cryosxt.py")
UA="openzl-public-datasets-acquisition/1.0"
ENTRY_URL="https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-10972/"
FAQ_URL="https://www.ebi.ac.uk/empiar/faq"
SLICE_BYTES=894916

mkdir -p "$DOWNLOAD_DIR/headers" "$DOWNLOAD_DIR/slices" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

file_size() { stat -c %s "$1" 2>/dev/null || echo 0; }

fetch_small() {
  local url="$1" target="$2"
  curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 5000000 --user-agent "$UA" --output "$target.part" "$url"
  mv "$target.part" "$target"
}

# range_fetch URL FIRST LAST TARGET -> writes TARGET.part and TARGET.part.h; returns 0 on an exact 206
range_fetch() {
  local url="$1" first="$2" last="$3" target="$4" want code
  want=$((last - first + 1))
  rm -f "$target.part" "$target.part.h"
  code="$(curl --fail --silent --show-error --location --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --max-filesize "$want" --user-agent "$UA" \
      --range "$first-$last" --dump-header "$target.part.h" --output "$target.part" \
      --write-out '%{http_code}' "$url")" || return 1
  [[ "$code" == "206" ]] || { echo "unexpected HTTP $code for $url range $first-$last"; return 1; }
  [[ "$(file_size "$target.part")" == "$want" ]] || { echo "short body for $url range $first-$last"; return 1; }
  return 0
}

with_retries() {
  local attempt
  for attempt in $(seq 1 20); do
    if "$@"; then return 0; fi
    local pause=$((attempt * 15)); (( pause > 180 )) && pause=180
    echo "  attempt $attempt failed; sleeping ${pause}s"
    sleep "$pause"
  done
  return 1
}

fetch_small "$ENTRY_URL" "$DOWNLOAD_DIR/empiar_10972_entry.json"
"${PY[@]}" check-entry "$DOWNLOAD_DIR/empiar_10972_entry.json"
fetch_small "$FAQ_URL" "$DOWNLOAD_DIR/empiar_faq.html"
"${PY[@]}" check-license "$DOWNLOAD_DIR/empiar_faq.html"

# Headers: mode 0, IMOD stamp, signed-byte flag, 946x946, pinned nz, nsymbt 0,
# pinned header SHA-256 and pinned total file size (from Content-Range).
while IFS=$'\t' read -r key path size nz _rest; do
  [[ "$key" == "key" ]] && continue
  url="https://ftp.ebi.ac.uk/empiar/world_availability/10972/data/$path"
  target="$DOWNLOAD_DIR/headers/$key.hdr"
  if [[ -f "$target" ]] && "${PY[@]}" check-header "$key" "$target" "$size" >/dev/null 2>&1; then
    echo "cache_hit header $key"
    continue
  fi
  if ! with_retries range_fetch "$url" 0 1023 "$target"; then
    echo "ERROR: could not fetch header of $key" >&2; exit 1
  fi
  total="$(tr -d '\r' < "$target.part.h" | awk 'tolower($1)=="content-range:"{split($3,a,"/"); v=a[2]} END{print v}')"
  [[ "$total" =~ ^[0-9]+$ ]] || { echo "ERROR: no Content-Range total for $key" >&2; exit 1; }
  "${PY[@]}" check-header "$key" "$target.part" "$total"
  mv "$target.part" "$target"; rm -f "$target.part.h"
done < "$RECIPE_DIR/scripts/tomograms.tsv"

# Sections.
count=0
SHA_LOG="$DOWNLOAD_DIR/slice_sha256.tsv"
printf 'key\tz\tsha256\n' > "$SHA_LOG.part"
while IFS=$'\t' read -r key z url first last pin; do
  count=$((count + 1))
  name="$(printf '%s_z%04d.i8' "$key" "$z")"
  target="$DOWNLOAD_DIR/slices/$name"
  if [[ -f "$target" ]] && digest="$("${PY[@]}" check-slice "$key" "$z" "$target" 2>/dev/null)"; then
    echo "cache_hit $name ($count)"
  else
    rm -f "$target"
    echo "fetch $name bytes $first-$last ($count)"
    if ! with_retries range_fetch "$url" "$first" "$last" "$target"; then
      echo "ERROR: could not fetch $name" >&2; exit 1
    fi
    if ! digest="$("${PY[@]}" check-slice "$key" "$z" "$target.part")"; then
      echo "ERROR: $name failed validation; removed" >&2
      rm -f "$target.part" "$target.part.h"; exit 1
    fi
    mv "$target.part" "$target"; rm -f "$target.part.h"
  fi
  printf '%s\t%s\t%s\n' "$key" "$z" "$digest" >> "$SHA_LOG.part"
done < <("${PY[@]}" plan)
mv "$SHA_LOG.part" "$SHA_LOG"

if (( count != 120 )); then
  echo "ERROR: slice plan yielded $count sections, expected 120" >&2
  exit 1
fi
[[ "$(find "$DOWNLOAD_DIR/slices" -name '*.i8' -size "${SLICE_BYTES}c" | wc -l)" == "120" ]] || { echo "ERROR: slice directory does not hold exactly 120 sections" >&2; exit 1; }
echo "[$(date -Is)] download done dataset=$DATASET_ID sections=$count"
