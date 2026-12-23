#!/usr/bin/env bash
# Fetch the 176 pinned Sigma S6 ice-radar GeoTIFFs (files.tsv) from the five
# PANGAEA MOSAiC leg datasets (929434/929435/929438/929439/929440).
#
# 1. Leg data matrices (?format=textfile): must carry the CC-BY-4.0 license
#    line; the selection is re-derived from them and must equal files.tsv.
# 2. Tape staging: PANGAEA answers HTTP 503 ("Please wait", Retry-After) until
#    a file is restored from tape (~5-10 min, several files in parallel).
#    A one-byte range GET is first sent for every pending file to queue its
#    restore; then pending files are polled in rounds within a wall-clock
#    budget for the whole run (TOTAL_BUDGET seconds, default 5.5 h).
#    503 bodies are never kept (curl --fail drops them).
# 3. Payload: curl -fL -C - with --speed-limit/--speed-time (no hard
#    --max-time; poll rounds are the retries, since curl --retry would sleep on
#    every 503); a file is accepted only if it is exactly 1,051,674 bytes,
#    passes the full TIFF invariant check of scripts/s6_tiff.py and matches the
#    SHA-256 pinned in files.tsv (column 10). Valid files are kept across
#    re-runs; anything not listed in files.tsv is removed.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
MATRIX_DIR="$DOWNLOAD_DIR/matrices"
FILE_DIR="$DOWNLOAD_DIR/files"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PINNED="$RECIPE_DIR/files.tsv"
SELECT="$RECIPE_DIR/scripts/s6_select.py"
TIFF="$RECIPE_DIR/scripts/s6_tiff.py"
UA="openzl-public-datasets-acquisition/1.0"
LEGS="929434 929435 929438 929439 929440"
EXPECTED_FILES=176
FILE_BYTES=1051674
# Wall-clock budget for the whole run (driver limit is 6 h); polling stops
# with exit 75 when the next round would exceed it.
TOTAL_BUDGET="${TOTAL_BUDGET:-19800}"
ROUND_SLEEP="${ROUND_SLEEP:-120}"

mkdir -p "$MATRIX_DIR" "$FILE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$TIFF" selftest

# 1. Data matrices, license, selection.
# The textfile endpoint is overloaded and answers a generic HTML 503 to
# roughly 3 of 4 requests (observed 2026-12-23), so each matrix is retried
# in a patient loop (MATRIX_ATTEMPTS x MATRIX_SLEEP s). A matrix already on
# disk from an earlier run is kept if it still passes the license check.
MATRIX_ATTEMPTS="${MATRIX_ATTEMPTS:-80}"
MATRIX_SLEEP="${MATRIX_SLEEP:-15}"
pairs=()
for id in $LEGS; do
  out="$MATRIX_DIR/PANGAEA.$id.txt"
  rm -f "$out.part"
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && [ -s "$out" ] \
     && python3 -I "$SELECT" check-license "$out" >/dev/null 2>&1; then
    echo "matrix $id: cached"
    pairs+=("$id=$out")
    continue
  fi
  rm -f "$out"
  attempt=0
  while :; do
    attempt=$((attempt + 1))
    code="$(curl --fail --silent --location \
      --connect-timeout 60 --max-time 900 --max-filesize 20000000 --user-agent "$UA" \
      --output "$out.part" --write-out '%{http_code}' \
      "https://doi.pangaea.de/10.1594/PANGAEA.$id?format=textfile" 2>/dev/null)" && break
    rm -f "$out.part"
    if [ "$attempt" -ge "$MATRIX_ATTEMPTS" ]; then
      echo "FATAL: matrix $id still failing after $attempt attempts (last http=$code)" >&2
      exit 75
    fi
    [ $((attempt % 10)) = 0 ] && echo "matrix $id: attempt $attempt http=$code, retrying"
    sleep "$MATRIX_SLEEP"
  done
  mv "$out.part" "$out"
  echo "matrix $id: ok after $attempt attempt(s), $(stat -c %s "$out") bytes"
  pairs+=("$id=$out")
done
python3 -I "$SELECT" check-license "$MATRIX_DIR"/PANGAEA.*.txt
python3 -I "$SELECT" select "$DOWNLOAD_DIR/selection.tsv" "${pairs[@]}"
python3 -I "$SELECT" compare "$DOWNLOAD_DIR/selection.tsv" "$PINNED"

n_pinned=$(($(wc -l < "$PINNED") - 1))
if [ "$n_pinned" != "$EXPECTED_FILES" ]; then
  echo "FATAL: files.tsv lists $n_pinned files, expected $EXPECTED_FILES" >&2
  exit 1
fi
if awk -F'\t' -v b="$FILE_BYTES" 'NR > 1 && $9 != b { bad = 1 } END { exit !bad }' "$PINNED"; then
  echo "FATAL: files.tsv pins a size other than $FILE_BYTES" >&2
  exit 1
fi
if awk -F'\t' 'NR > 1 && (length($10) != 64 || $10 ~ /[^0-9a-f]/) { bad = 1 } END { exit !bad }' "$PINNED"; then
  echo "FATAL: files.tsv lacks a sha256 pin for some file" >&2
  exit 1
fi

# Only pinned files may live in the file directory.
shopt -s nullglob
for f in "$FILE_DIR"/*; do
  base="$(basename "$f")"
  stem="${base%.part}"
  if ! awk -F'\t' -v n="$stem" 'NR > 1 && $7 == n { found = 1 } END { exit !found }' "$PINNED"; then
    echo "removing unpinned $base"
    rm -f "$f"
  fi
done
shopt -u nullglob

sha_ok() {  # <file> <expected sha256>
  [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ]
}
valid_file() {  # <file> <expected sha256>
  [ -f "$1" ] && [ "$(stat -c %s "$1")" = "$FILE_BYTES" ] && sha_ok "$1" "$2" \
    && python3 -I "$TIFF" check "$1" >/dev/null
}

# Pending list: url<TAB>filename<TAB>sha256
pending="$DOWNLOAD_DIR/pending.tsv"
: > "$pending"
cached=0
while IFS=$'\t' read -r -u 3 seq _leg _pid _ts _lat _lon name url _size sha; do
  [ "$seq" = "seq" ] && continue
  if [ "${FORCE_DOWNLOAD:-0}" != "1" ] && valid_file "$FILE_DIR/$name" "$sha"; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$FILE_DIR/$name"
  printf '%s\t%s\t%s\n' "$url" "$name" "$sha" >> "$pending"
done 3< "$PINNED"
echo "cached valid files: $cached; pending: $(wc -l < "$pending")"

# 2. Queue tape restores with a one-byte range GET for every pending file.
queued=0
while IFS=$'\t' read -r -u 3 url name _sha; do
  code="$(curl --silent --location --connect-timeout 60 --max-time 120 --user-agent "$UA" \
    --range 0-0 --output /dev/null --write-out '%{http_code}' "$url" || true)"
  queued=$((queued + 1))
  [ $((queued % 25)) = 0 ] && echo "queued $queued (last http=$code)"
  sleep 0.5
done 3< "$pending"
echo "restore requests sent: $queued"

# 3. Poll rounds.
tape_waited=0
round=0
fetched=0
while [ -s "$pending" ]; do
  round=$((round + 1))
  next="$pending.next"
  : > "$next"
  n503=0; nerr=0; got=0
  while IFS=$'\t' read -r -u 3 url name sha; do
    out="$FILE_DIR/$name"
    part="$out.part"
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$FILE_BYTES" ]; then rm -f "$part"; fi
    rc=0
    code="$(curl --fail --silent --show-error --location -C - \
      --connect-timeout 60 --speed-limit 1024 --speed-time 120 \
      --max-filesize "$((FILE_BYTES + 65536))" --user-agent "$UA" \
      --output "$part" --write-out '%{http_code}' "$url" 2>/dev/null)" || rc=$?
    if [ -f "$part" ] && [ "$(stat -c %s "$part")" = "$FILE_BYTES" ]; then
      if sha_ok "$part" "$sha" && python3 -I "$TIFF" check "$part" >/dev/null; then
        mv "$part" "$out"
        got=$((got + 1)); fetched=$((fetched + 1))
        continue
      fi
      echo "INVALID payload for $name (size ok, sha256 or TIFF check failed); discarding"
      sha256sum "$part" || true
      python3 -I "$TIFF" check "$part" || true
      rm -f "$part"
      nerr=$((nerr + 1))
    elif [ "$code" = 503 ]; then
      n503=$((n503 + 1))
    else
      # Keep a partial 200/206 body for -C - resume; drop anything else.
      if [ "$code" != 200 ] && [ "$code" != 206 ]; then rm -f "$part"; fi
      nerr=$((nerr + 1))
      echo "round $round: $name curl rc=$rc http=$code"
    fi
    printf '%s\t%s\t%s\n' "$url" "$name" "$sha" >> "$next"
    sleep 0.3
  done 3< "$pending"
  mv "$next" "$pending"
  left="$(wc -l < "$pending")"
  echo "[$(date -Is)] round $round: fetched $got, still staging (503) $n503, other errors $nerr, pending $left, total fetched $fetched, tape wait ${tape_waited}s, elapsed ${SECONDS}s"
  [ "$left" = 0 ] && break
  if [ $((SECONDS + ROUND_SLEEP + 2 * left)) -gt "$TOTAL_BUDGET" ]; then
    echo "FATAL: $left files still unavailable after ${SECONDS}s wall clock (budget ${TOTAL_BUDGET}s); re-run later (valid files are kept)" >&2
    exit 75
  fi
  sleep "$ROUND_SLEEP"
  tape_waited=$((tape_waited + ROUND_SLEEP))
done

# Final check of the complete set.
nvalid=0
while IFS=$'\t' read -r -u 3 seq _leg _pid _ts _lat _lon name _url _size sha; do
  [ "$seq" = "seq" ] && continue
  if ! valid_file "$FILE_DIR/$name" "$sha"; then
    echo "FATAL: $name missing or invalid after download" >&2
    exit 1
  fi
  nvalid=$((nvalid + 1))
done 3< "$PINNED"
if [ "$nvalid" != "$EXPECTED_FILES" ]; then
  echo "FATAL: $nvalid valid files, expected $EXPECTED_FILES" >&2
  exit 1
fi
rm -f "$pending"
echo "all $nvalid files valid; fetched=$fetched cached=$cached tape_waited=${tape_waited}s"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
