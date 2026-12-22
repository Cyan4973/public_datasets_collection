#!/usr/bin/env bash
# Fetch the 125 NOAA NAM CONUS-nest composite reflectivity (REFC) GRIB2 messages
# (00 UTC cycle, forecast hour 1, every 15th day 2021-09-16..2026-10-26) from the
# public NODD bucket s3://noaa-nam-pds by HTTP range GET, using the byte ranges pinned
# in scripts/plan.tsv (see discover.sh). Whole ~0.95 GB conusnest files are NEVER
# fetched: every range is checked to be numeric and < 4 MB before curl runs, and
# curl is capped with --max-filesize.
# For every date the .idx (~49 KB) is fetched too and must still list the REFC line
# at the pinned offset with the pinned length.
# Each message must have the pinned size, start with 'GRIB', end with '7777', match
# the pinned sha256 (where pinned) and fully decode with the pinned layout (grid 3.30
# 1799x1059, product 4.0 16/196 f01, DRS 5.3 R=-2000 E=0 D=2 nbits=15 order 2,
# bitmap indicator 0 with exactly 1,905,065 present points).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_nam_conusnest_refc_composite_reflectivity_codes_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/nam_refc_grib2.py"
BASE="https://noaa-nam-pds.s3.amazonaws.com"
UA="openzl-public-datasets-nam-refc-download/1.0"
EXPECTED=125
MAX_MSG=4000000

mkdir -p "$DL/grib" "$DL/idx" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

file_url() { echo "$BASE/nam.$1/nam.t00z.conusnest.hiresf01.tm00.grib2"; }

# Liveness: one-byte range GET of the first date's GRIB2 file.
first_day="$(awk -F'\t' 'NR==2{print $1}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$(file_url "$first_day")" \
  || { echo "bucket not reachable for $first_day" >&2; exit 1; }

valid_msg() {  # file length sha  -> 0 if size/magic/sha OK
  local f="$1" len="$2" sha="$3"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$len" ]] || return 1
  [[ "$(head -c 4 "$f")" == "GRIB" ]] || return 1
  [[ "$(tail -c 4 "$f")" == "7777" ]] || return 1
  if [[ "$sha" != "-" ]]; then
    [[ "$(sha256sum "$f" | awk '{print $1}')" == "$sha" ]] || return 1
  fi
  return 0
}

MANIFEST_TMP="$DL/messages.tsv.tmp"
printf 'date\toffset\tlength\tsha256\turl\n' > "$MANIFEST_TMP"
n=0
failed=0
while IFS=$'\t' read -r day off len sha; do
  [[ "$day" == "date" || -z "$day" ]] && continue
  n=$((n + 1))
  if ! [[ "$day" =~ ^20[0-9]{6}$ && "$off" =~ ^[0-9]+$ && "$len" =~ ^[0-9]+$ ]] || (( len < 300000 || len > MAX_MSG )); then
    echo "malformed plan row: $day $off $len" >&2; exit 1
  fi
  url="$(file_url "$day")"
  idx="$DL/idx/$day.idx"
  out="$DL/grib/$day.grib2"

  # 1) .idx must still list the REFC message at the pinned byte range.
  if ! { [[ -s "$idx" ]] && python3 -I "$PARSER" check-idx "$idx" "$day" "$off" "$len" > /dev/null 2>&1; }; then
    if ! curl -fsS --retry 10 --retry-delay 5 --max-time 120 --max-filesize 1000000 \
        --user-agent "$UA" -o "$idx.part" "$url.idx"; then
      echo "FAILED idx $day"; rm -f "$idx.part"; failed=$((failed + 1)); continue
    fi
    mv "$idx.part" "$idx"
  fi
  if ! python3 -I "$PARSER" check-idx "$idx" "$day" "$off" "$len"; then
    echo "idx for $day no longer lists REFC at $off+$len (upstream file changed)" >&2
    exit 1
  fi

  # 2) Range GET of exactly the REFC message.
  if valid_msg "$out" "$len" "$sha"; then
    echo "cache_hit $day"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$out.part"
      if curl -fsS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
          --max-filesize "$MAX_MSG" --user-agent "$UA" \
          -r "$off-$((off + len - 1))" -o "$out.part" "$url"; then
        if valid_msg "$out.part" "$len" "$sha"; then
          mv "$out.part" "$out"; ok=1; break
        fi
        echo "  invalid payload attempt=$attempt day=$day size=$(stat -c %s "$out.part") head=$(head -c 8 "$out.part" | tr -c '[:print:]' '.')"
      else
        echo "  curl failed attempt=$attempt day=$day"
      fi
      sleep $((attempt * 5))
    done
    rm -f "$out.part"
    if [[ $ok -ne 1 ]]; then echo "FAILED $day"; failed=$((failed + 1)); continue; fi
  fi

  # 3) Semantic validation: full decode with the pinned layout asserted.
  if ! python3 -I "$PARSER" check "$out" "$day" > "$DL/check/$day.json"; then
    echo "semantic check failed for $day (NAM REFC packing/layout changed?)" >&2
    rm -f "$out" "$DL/check/$day.json"; exit 1
  fi
  got_sha="$(sha256sum "$out" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$day" "$off" "$len" "$got_sha" "$url" >> "$MANIFEST_TMP"
  echo "ok $day $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("groups=%d max=%d (%.2f dBZ) distinct=%d floor=%.4f" % (d["ngroups"],d["code_max"],d["dbz_max"],d["distinct_codes"],d["floor_fraction"]))' "$DL/check/$day.json") sha256=$got_sha"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed date(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq $EXPECTED ]] || { echo "plan has $n dates, expected $EXPECTED" >&2; exit 1; }
mv "$MANIFEST_TMP" "$DL/messages.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID messages=$n bytes_on_disk=$total_bytes"
