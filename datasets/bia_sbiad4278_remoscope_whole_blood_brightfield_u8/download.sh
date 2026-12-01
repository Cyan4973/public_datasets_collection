#!/usr/bin/env bash
# Range-fetch one mid-run camera frame from each of the 136 Remoscope image
# stores of BioImage Archive study S-BIAD4278 (CC BY 4.0), never the whole
# 6.9-15.9 GB ZIP64 stores.
#
# 1. Study JSON (license attribute must read "CC BY 4.0") and the pinned
#    acquisition_filelist.json (size + SHA-256): the 136 image stores and their
#    sizes must equal stores_pinned.tsv.
# 2. Per store: 4096-byte tail -> ZIP64 EOCD (entries, CD offset/size must equal
#    the pins) -> exact central directory -> '.zarray' member (dtype |u1,
#    compressor/filters null, chunks [772,1032,1], order C) -> local header +
#    payload of the middle present chunk '0.0.k' (k pinned per store). The
#    local header is re-parsed with its own name/extra lengths; name, method 0,
#    sizes, and CRC-32 must match the central directory. Frames with < 50
#    distinct values, a value range < 64, or a modal value > 50 % of pixels are
#    rejected and the deterministic fallback (k+1, k-1, k+2, ...) is fetched.
# 3. Per store: a small window of <exp>_image_metadata.csv holding the selected
#    frame's telemetry row (led_pwm_val, mean_pixel_val, ...). Provenance only,
#    never emitted; a miss is logged, not fatal.
# Every range response must be HTTP 206 with the exact Content-Range and total.
# Re-runs reuse validated cached files; FORCE_DOWNLOAD=1 starts over.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="bia_sbiad4278_remoscope_whole_blood_brightfield_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
TOOL="$RECIPE_DIR/scripts/remo_tool.py"
PINS="$RECIPE_DIR/stores_pinned.tsv"
BASE="https://ftp.ebi.ac.uk/pub/databases/biostudies/S-BIAD/278/S-BIAD4278/Files/remoscope_ICU_healthy"
STUDY_URL="https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD4278"
FILELIST_URL="$BASE/filelist/acquisition_filelist.json"
FILELIST_SIZE=204520
FILELIST_SHA256="f333fa3b3720cdf354482d6619d2229afbd95974981b1889784c348044884398"
EXPECTED_STORES=136
UA="openzl-public-datasets-remoscope/1.0"
INTERVAL="${REQUEST_INTERVAL:-0.2}"

mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -rf "$DL/tail" "$DL/cd" "$DL/zarray" "$DL/member" "$DL/telemetry" "$DL/study.json" "$DL/acquisition_filelist.json"
fi
mkdir -p "$DL/tail" "$DL/cd" "$DL/zarray" "$DL/member" "$DL/telemetry"

py() { python3 -I "$TOOL" "$@"; }

# get URL OUT MAXBYTES : small whole-object GET.
get() {
  local url="$1" out="$2" max="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 8 --retry-all-errors --retry-max-time 900 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 --max-filesize "$max" \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
  sleep "$INTERVAL"
}

# range URL START END OUT : exact inclusive byte range, headers to OUT.h.
range() {
  local url="$1" start="$2" end="$3" out="$4"
  rm -f "$out.part" "$out.h.part"
  curl --fail --silent --show-error --location --retry 8 --retry-all-errors --retry-max-time 900 \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 \
    --max-filesize "$((end - start + 1 + 4096))" --user-agent "$UA" \
    --range "$start-$end" --dump-header "$out.h.part" --output "$out.part" "$url"
  mv "$out.h.part" "$out.h"
  mv "$out.part" "$out"
  sleep "$INTERVAL"
}

# 1. Study identity, license, file inventory.
get "$STUDY_URL" "$DL/study.json" 2000000
if [ ! -s "$DL/acquisition_filelist.json" ] || \
   [ "$(sha256sum "$DL/acquisition_filelist.json" | cut -d' ' -f1)" != "$FILELIST_SHA256" ]; then
  get "$FILELIST_URL" "$DL/acquisition_filelist.json" 4000000
fi
size="$(wc -c < "$DL/acquisition_filelist.json" | tr -d ' ')"
sha="$(sha256sum "$DL/acquisition_filelist.json" | cut -d' ' -f1)"
if [ "$size" != "$FILELIST_SIZE" ] || [ "$sha" != "$FILELIST_SHA256" ]; then
  echo "FATAL: acquisition_filelist.json size/sha256 $size/$sha differ from pins" >&2
  exit 1
fi
py check-study --study "$DL/study.json" --filelist "$DL/acquisition_filelist.json" \
  --pins "$PINS" --csv-sizes-out "$DL/telemetry/csv_sizes.tsv"

declare -A CSV_SIZE
while IFS=$'\t' read -r exp csz; do CSV_SIZE["$exp"]="$csz"; done < "$DL/telemetry/csv_sizes.tsv"

n_stores=0
n_fallback=0
n_tel_miss=0
while IFS=$'\t' read -r -u 3 exp store_size _entries _cd_off _cd_size chunk_count _mid_k; do
  [ "$exp" = "experiment" ] && continue
  n_stores=$((n_stores + 1))
  url="$BASE/data/$exp/${exp}_images.zarr.zip"

  # 2a. tail -> central directory location (checked against pins)
  t="$DL/tail/$exp.tail.bin"
  if [ ! -s "$t" ] || ! py locate --pins "$PINS" --experiment "$exp" --tail "$t" --headers "$t.h" >/dev/null 2>&1; then
    range "$url" "$((store_size - 4096))" "$((store_size - 1))" "$t"
  fi
  loc="$(py locate --pins "$PINS" --experiment "$exp" --tail "$t" --headers "$t.h")"
  read -r cs ce <<<"$loc"

  # 2b. exact central directory
  c="$DL/cd/$exp.cd.bin"
  if [ ! -s "$c" ] || ! py check-range --headers "$c.h" --file "$c" --start "$cs" --end "$ce" --total "$store_size" >/dev/null 2>&1; then
    range "$url" "$cs" "$ce" "$c"
  fi
  py check-range --headers "$c.h" --file "$c" --start "$cs" --end "$ce" --total "$store_size"

  # 2c. .zarray member
  zr="$(py zarray-range --pins "$PINS" --experiment "$exp" --cd "$c")"
  read -r zs ze <<<"$zr"
  z="$DL/zarray/$exp.zarray.bin"
  if [ ! -s "$z" ] || ! py check-range --headers "$z.h" --file "$z" --start "$zs" --end "$ze" --total "$store_size" >/dev/null 2>&1; then
    range "$url" "$zs" "$ze" "$z"
  fi
  py check-range --headers "$z.h" --file "$z" --start "$zs" --end "$ze" --total "$store_size"
  py check-zarray --pins "$PINS" --experiment "$exp" --cd "$c" --file "$z"

  # 2d. middle present chunk (deterministic fallbacks if degenerate)
  m="$DL/member/$exp.member.bin"
  chosen=""
  attempt=0
  while :; do
    cand="$(py candidate --pins "$PINS" --experiment "$exp" --cd "$c" --attempt "$attempt")"
    if [ "$cand" = "NONE" ]; then
      echo "FATAL: $exp: no acceptable frame among fallback candidates" >&2
      exit 1
    fi
    read -r k ms me <<<"$cand"
    if [ -s "$m" ] && [ -s "$DL/member/$exp.chunk" ] && [ "$(cat "$DL/member/$exp.chunk")" = "$k" ] && \
       py check-range --headers "$m.h" --file "$m" --start "$ms" --end "$me" --total "$store_size" >/dev/null 2>&1; then
      :
    else
      rm -f "$DL/member/$exp.chunk"
      range "$url" "$ms" "$me" "$m"
      printf '%s\n' "$k" > "$DL/member/$exp.chunk"
    fi
    py check-range --headers "$m.h" --file "$m" --start "$ms" --end "$me" --total "$store_size"
    set +e
    py check-member --pins "$PINS" --experiment "$exp" --cd "$c" --file "$m" --chunk "$k" --frame-pins "$RECIPE_DIR/frames_pinned.tsv"
    rc=$?
    set -e
    if [ "$rc" = 0 ]; then chosen="$k"; break; fi
    if [ "$rc" != 3 ]; then echo "FATAL: $exp chunk $k failed validation" >&2; exit 1; fi
    attempt=$((attempt + 1))
    n_fallback=$((n_fallback + 1))
  done

  # 3. telemetry row of the chosen frame (provenance only)
  tj="$DL/telemetry/$exp.json"
  if [ ! -s "$tj" ] || [ "$(python3 -I -c 'import json,sys; print(int(json.load(open(sys.argv[1]))["im_counter"] or -1))' "$tj" 2>/dev/null)" != "$chosen" ]; then
    rm -f "$tj"
    curl_url="$BASE/data/$exp/${exp}_image_metadata.csv"
    csz="${CSV_SIZE[$exp]}"
    th="$DL/telemetry/$exp.head.csv"
    [ -s "$th" ] || range "$curl_url" 0 4095 "$th"
    out="$(py telemetry --head "$th" --chunk "$chosen" --chunk-count "$chunk_count" --csv-size "$csz" --out "$tj")"
    for _ in 1 2 3 4 5 6; do
      read -r st a b <<<"$out"
      [ "$st" = "NEXT" ] || break
      w="$DL/telemetry/$exp.window.csv"
      range "$curl_url" "$a" "$b" "$w"
      out="$(py telemetry --head "$th" --window "$w" --start "$a" --chunk "$chosen" --csv-size "$csz" --out "$tj")"
      rm -f "$w" "$w.h"
    done
    if [ ! -s "$tj" ]; then
      echo "WARN: $exp: telemetry row for frame $chosen not found ($out)"
      n_tel_miss=$((n_tel_miss + 1))
    fi
  fi
  echo "store $exp done chunk=$chosen ($n_stores/$EXPECTED_STORES)"
done 3< "$PINS"

if [ "$n_stores" != "$EXPECTED_STORES" ]; then
  echo "FATAL: processed $n_stores stores, expected $EXPECTED_STORES" >&2
  exit 1
fi
echo "stores=$n_stores fallbacks=$n_fallback telemetry_misses=$n_tel_miss"
du -sb "$DL" | awk '{print "download_dir_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
