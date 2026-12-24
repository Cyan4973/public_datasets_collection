#!/usr/bin/env bash
# Fetch the Forel-Ule (FU) field of 20 pinned monthly NetCDF-4 files of
# PANGAEA 904266 (Pitarch et al. 2019, OC-CCI v4.0 Hue/FU/SD, 4 km global) by
# HTTP byte ranges, without downloading the whole files (~50-60 MB each;
# about 60 MB are transferred in total).
#
# 1. PANGAEA ?format=textfile metadata: must state CC-BY-4.0, list the 256
#    monthly files and every pinned file.
# 2. One-byte range GET per pending month to trigger PANGAEA tape staging (the
#    server answers HTTP 503 "loading from tape" until a file is staged, which
#    can take tens of minutes per file).
# 3. Round-robin over the pending months: a month that still answers 503 is
#    skipped and revisited; when a full pass makes no progress the script
#    sleeps (Retry-After, clamped to 60-600 s) within a total tape-wait budget
#    (TAPE_WAIT_BUDGET seconds, default 5 h). Exceeding it exits 75; re-runs
#    keep validated months.
# 4. Per month, scripts/fu_h5.py walks the HDF5 structure on the ranges
#    fetched so far and names the next missing byte range: superblock v2 +
#    root object header (8 KiB at 0), the FU object header and its v1 B-tree
#    (8 KiB at the FU address), then exactly the single deflate chunk
#    (~2.5-3.5 MB). Every response must be HTTP 206 with the exact
#    Content-Range, the pinned file size and the pinned ETag.
# 5. scripts/fu_h5.py check-month re-checks the metadata checksums, that the
#    FU object header / B-tree / chunk positions equal months.tsv, that the
#    chunk inflates to exactly 149,299,200 bytes (1 x 4320 x 8640 float32),
#    and that every value is NaN or an exact integer 0..21.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATASET_ID="pangaea_pitarch2019_occci_monthly_forel_ule_index_u8"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RANGE_DIR="$DOWNLOAD_DIR/ranges"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
H5="$RECIPE_DIR/scripts/fu_h5.py"
PINNED="$RECIPE_DIR/months.tsv"
UA="openzl-public-datasets-acquisition/1.0"
BASE_URL="https://hs.pangaea.de/Maps/PitarchJ-etal_2019"
META_URL="https://doi.pangaea.de/10.1594/PANGAEA.904266?format=textfile"
EXPECTED_MONTHS=20
TAPE_WAIT_BUDGET="${TAPE_WAIT_BUDGET:-18000}"
tape_waited=0
last_retry_after=60

mkdir -p "$DOWNLOAD_DIR" "$RANGE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID dir=$DOWNLOAD_DIR"

python3 -I "$H5" selftest

n_pinned=$(($(wc -l < "$PINNED") - 1))
if [ "$n_pinned" != "$EXPECTED_MONTHS" ]; then
  echo "FATAL: months.tsv has $n_pinned rows, expected $EXPECTED_MONTHS" >&2
  exit 1
fi

# range_get URL START END OUT HDR
#   returns 0 on HTTP 206 (files moved into place), 2 on HTTP 503 (tape
#   staging; Retry-After remembered); exits the script after 8 other failures.
range_get() {
  local url="$1" start="$2" end="$3" out="$4" hdr="$5"
  local want=$((end - start + 1)) attempt=0 rc code ra
  while :; do
    rm -f "$out.part" "$hdr.part"
    rc=0
    code="$(curl --silent --show-error --location --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 --max-filesize "$((want + 65536))" \
      --user-agent "$UA" --range "$start-$end" \
      --dump-header "$hdr.part" --output "$out.part" --write-out '%{http_code}' \
      "$url")" || rc=$?
    if [ "$rc" = 0 ] && [ "$code" = 206 ]; then
      mv "$hdr.part" "$hdr"
      mv "$out.part" "$out"
      return 0
    fi
    if [ "$code" = 503 ]; then
      ra="$(grep -i '^retry-after:' "$hdr.part" 2>/dev/null | tail -n 1 | tr -dc '0-9' || true)"
      [ -n "$ra" ] || ra=60
      last_retry_after="$ra"
      rm -f "$out.part" "$hdr.part"
      return 2
    fi
    attempt=$((attempt + 1))
    echo "range $start-$end of $(basename "$url") failed: curl rc=$rc http=$code (attempt $attempt)"
    if [ "$attempt" -ge 8 ]; then
      rm -f "$out.part" "$hdr.part"
      echo "FATAL: giving up on bytes $start-$end of $url" >&2
      exit 1
    fi
    sleep $((attempt * attempt * 10))
  done
}

# fetch_month MONTH FILE FILE_BYTES ETAG
#   returns 0 when the month is complete and validated, 2 when it is still
#   staging from tape; exits the script on any validation failure.
fetch_month() {
  local month="$1" fname="$2" fbytes="$3" etag="$4"
  local url="$BASE_URL/$fname" mdir="$RANGE_DIR/$1" rounds=0 next rs re rc line
  mkdir -p "$mdir"
  # Drop anything that is not a completed range file.
  find "$mdir" -mindepth 1 -maxdepth 1 ! -name 'r_*_*.bin' ! -name 'r_*_*.headers' -exec rm -rf {} +
  rc=0
  range_get "$url" 0 0 "$mdir/stage.bin" "$mdir/stage.headers" || rc=$?
  [ "$rc" = 0 ] || return "$rc"
  python3 -I "$H5" check-headers "$mdir/stage.headers" 0 0 "$fbytes" "$etag" || exit 1
  rm -f "$mdir/stage.bin" "$mdir/stage.headers"
  while :; do
    next="$(python3 -I "$H5" need "$mdir" "$fbytes")" || exit 1
    [ "$next" = complete ] && break
    rounds=$((rounds + 1))
    if [ "$rounds" -gt 12 ]; then
      echo "FATAL: $month needs more than 12 ranges; HDF5 layout is not as expected" >&2
      exit 1
    fi
    read -r rs re <<< "$next"
    rc=0
    range_get "$url" "$rs" "$re" "$mdir/r_${rs}_${re}.bin" "$mdir/r_${rs}_${re}.headers" || rc=$?
    [ "$rc" = 0 ] || return "$rc"
    if ! python3 -I "$H5" check-headers "$mdir/r_${rs}_${re}.headers" "$rs" "$re" "$fbytes" "$etag"; then
      rm -f "$mdir/r_${rs}_${re}.bin" "$mdir/r_${rs}_${re}.headers"
      echo "FATAL: bad response headers for $month bytes $rs-$re" >&2
      exit 1
    fi
  done
  line="$(python3 -I "$H5" check-month "$mdir" "$PINNED" "$month")" || exit 1
  echo "$line"
  touch "$mdir/OK"
  return 0
}

# 1. License / file listing.
rm -f "$DOWNLOAD_DIR/PANGAEA.904266.txt.part"
curl --fail --silent --show-error --location --retry 8 --retry-delay 10 --retry-all-errors \
  --connect-timeout 60 --max-time 300 --max-filesize 2000000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/PANGAEA.904266.txt.part" "$META_URL"
mv "$DOWNLOAD_DIR/PANGAEA.904266.txt.part" "$DOWNLOAD_DIR/PANGAEA.904266.txt"
python3 -I "$H5" check-license "$DOWNLOAD_DIR/PANGAEA.904266.txt"
while IFS=$'\t' read -r month fname _rest; do
  [ "$month" = "month" ] && continue
  if ! grep -qF "$BASE_URL/$fname" "$DOWNLOAD_DIR/PANGAEA.904266.txt"; then
    echo "FATAL: $fname is not listed in the PANGAEA 904266 metadata" >&2
    exit 1
  fi
done < "$PINNED"

# Only pinned months may live in the range directory.
shopt -s nullglob
for d in "$RANGE_DIR"/*; do
  m="$(basename "$d")"
  if ! awk -F'\t' -v m="$m" 'NR > 1 && $1 == m { f = 1 } END { exit !f }' "$PINNED"; then
    echo "removing unpinned $m"
    rm -rf "$d"
  fi
done
shopt -u nullglob

# Re-validate months completed by an earlier run.
declare -a pending=()
declare -A FNAME=() FBYTES=() ETAG=()
cached=0
while IFS=$'\t' read -r -u 3 month fname fbytes etag _rest; do
  [ "$month" = "month" ] && continue
  FNAME[$month]="$fname"; FBYTES[$month]="$fbytes"; ETAG[$month]="$etag"
  mdir="$RANGE_DIR/$month"
  if [ -f "$mdir/OK" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if python3 -I "$H5" check-month "$mdir" "$PINNED" "$month"; then
      cached=$((cached + 1))
      continue
    fi
    echo "cached $month failed validation; refetching"
  fi
  rm -rf "$mdir"
  pending+=("$month")
done 3< "$PINNED"
echo "cached=$cached pending=${#pending[@]}"

# 2. Stage triggers for every pending month (503 answers expected).
for month in "${pending[@]}"; do
  curl --silent --location --connect-timeout 60 --max-time 120 --user-agent "$UA" \
    --range 0-0 --output /dev/null --write-out "stage trigger $month: HTTP %{http_code}\n" \
    "$BASE_URL/${FNAME[$month]}" || true
done

# 3./4./5. Round-robin until every month is complete.
fetched=0
while [ "${#pending[@]}" -gt 0 ]; do
  declare -a still=()
  for month in "${pending[@]}"; do
    rc=0
    fetch_month "$month" "${FNAME[$month]}" "${FBYTES[$month]}" "${ETAG[$month]}" || rc=$?
    if [ "$rc" = 0 ]; then
      fetched=$((fetched + 1))
    else
      still+=("$month")
    fi
  done
  if [ "${#still[@]}" -gt 0 ] && [ "${#still[@]}" = "${#pending[@]}" ]; then
    ra="$last_retry_after"
    [ "$ra" -ge 60 ] || ra=60
    [ "$ra" -le 600 ] || ra=600
    if [ $((tape_waited + ra)) -gt "$TAPE_WAIT_BUDGET" ]; then
      echo "FATAL: ${#still[@]} months still staging from tape after ${tape_waited}s (budget ${TAPE_WAIT_BUDGET}s): ${still[*]}; re-run later" >&2
      exit 75
    fi
    echo "[$(date -Is)] HTTP 503 (PANGAEA tape staging) for ${#still[@]} months (${still[*]}); waiting ${ra}s (waited ${tape_waited}s so far)"
    sleep "$ra"
    tape_waited=$((tape_waited + ra))
  fi
  pending=("${still[@]}")
  unset still
done

# Record the validated chunk digests (re-checked by build and verify).
: > "$DOWNLOAD_DIR/chunks.sha256.part"
while IFS=$'\t' read -r -u 3 month _rest; do
  [ "$month" = "month" ] && continue
  line="$(python3 -I "$H5" check-month "$RANGE_DIR/$month" "$PINNED" "$month")"
  sha="$(printf '%s\n' "$line" | tr ' ' '\n' | sed -n 's/^sha256=//p')"
  [ -n "$sha" ] || { echo "FATAL: no digest for $month" >&2; exit 1; }
  printf '%s  %s\n' "$sha" "$month" >> "$DOWNLOAD_DIR/chunks.sha256.part"
done 3< "$PINNED"
n_ok="$(wc -l < "$DOWNLOAD_DIR/chunks.sha256.part")"
if [ "$n_ok" != "$EXPECTED_MONTHS" ]; then
  echo "FATAL: only $n_ok of $EXPECTED_MONTHS months validated" >&2
  exit 1
fi
mv "$DOWNLOAD_DIR/chunks.sha256.part" "$DOWNLOAD_DIR/chunks.sha256"
echo "fetched=$fetched cached=$cached tape_waited=${tape_waited}s"
du -sb "$DOWNLOAD_DIR"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
