#!/usr/bin/env bash
# Fetch the NOAA NBM v4.2 CONUS core GRIB2 message
#   CEIL:cloud ceiling:1 hour fcst:prob <914.5:prob fcst 5/7:probability forecast
# (12z cycle, f001) for every 7th day from 2024-05-16 to 2025-05-08 (52 days) from the
# public NODD bucket s3://noaa-nbm-grib2-pds by HTTP range GET, using the byte ranges,
# whole-file sizes and ETags pinned in scripts/plan.tsv. Per day:
#   1) the .idx (~21 KB) must still give the pinned offset/length for the exact
#      descriptor string (never selected by message number);
#   2) a HEAD of the GRIB2 file must return the pinned Content-Length and ETag, i.e. the
#      upstream file is byte-identical to the one the plan was pinned against;
#   3) the range GET must have the pinned length, start with GRIB, end with 7777, match
#      the pinned sha256 where pinned, and fully decode with the pinned layout
#      (template 4.5 cat 6/13 P<914.50 m, grid 3.30 2345x1597 scan 0x50, DRS 5.0 with
#      R=0 E=0 D=0 nbits<=7, no bitmap, codes 0..100).
# Plan rows marked 'missing' are skipped, never substituted. Re-runs resume (valid
# messages are cache hits).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_nbm_conus_ceiling_below_3000ft_probability_pct_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/nbm_ceil_grib2.py"
BASE="https://noaa-nbm-grib2-pds.s3.amazonaws.com"
UA="openzl-public-datasets-nbm-download/1.0"
EXPECTED_DAYS=52

mkdir -p "$DL/grib" "$DL/idx" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

file_url() { echo "$BASE/blend.$1/12/core/blend.t12z.core.f001.co.grib2"; }

# Liveness: one-byte range GET of the first present day's file.
first_day="$(awk -F'\t' 'NR>1 && $2!="missing"{print $1; exit}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$(file_url "$first_day")" || { echo "bucket not reachable for $first_day" >&2; exit 1; }

valid_msg() {  # file length sha -> 0 if size/magic/sha OK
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
n_missing=0
failed=0
while IFS=$'\t' read -r day off len fsize etag sha; do
  [[ "$day" == "date" || -z "$day" || "$day" == \#* ]] && continue
  if [[ "$off" == "missing" ]]; then
    echo "skip $day (missing upstream when pinned; dropped, not substituted)"
    n_missing=$((n_missing + 1)); continue
  fi
  n=$((n + 1))
  url="$(file_url "$day")"
  idx="$DL/idx/$day.idx"
  out="$DL/grib/$day.grib2"

  # 1) .idx must still point at the pinned byte range of the exact descriptor.
  if ! { [[ -s "$idx" ]] && python3 -I "$PARSER" pick-idx "$idx" "$day" > /dev/null 2>&1; }; then
    if ! curl -fsS --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" -o "$idx.part" "$url.idx"; then
      echo "FAILED idx $day"; rm -f "$idx.part"; failed=$((failed + 1)); continue
    fi
    mv "$idx.part" "$idx"
  fi
  if ! got="$(python3 -I "$PARSER" pick-idx "$idx" "$day")"; then
    echo "FAILED idx parse $day"; rm -f "$idx"; failed=$((failed + 1)); continue
  fi
  if [[ "$got" != "$off $len" ]]; then
    echo "idx for $day gives '$got', pinned '$off $len' (upstream file changed)" >&2; exit 1
  fi

  if valid_msg "$out" "$len" "$sha"; then
    echo "cache_hit $day"
  else
    # 2) Whole-file identity: Content-Length and ETag must match the pin.
    if ! hdr="$(curl -fsS --retry 10 --retry-delay 5 --max-time 60 --user-agent "$UA" -I "$url" | tr -d '\r')"; then
      echo "FAILED HEAD $day"; failed=$((failed + 1)); continue
    fi
    got_size="$(awk 'tolower($1)=="content-length:"{print $2}' <<< "$hdr")"
    got_etag="$(awk 'tolower($1)=="etag:"{print $2}' <<< "$hdr" | tr -d '"')"
    if [[ "$got_size" != "$fsize" || "$got_etag" != "$etag" ]]; then
      echo "upstream file for $day changed: size/etag $got_size/$got_etag, pinned $fsize/$etag" >&2; exit 1
    fi
    # 3) Range GET of exactly the ceiling-probability message.
    rm -f "$out"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$out.part"
      if curl -fsS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" -r "$off-$((off + len - 1))" -o "$out.part" "$url"; then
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

  # 4) Semantic validation: full decode with the pinned layout asserted.
  if ! python3 -I "$PARSER" check "$out" "$day" > "$DL/check/$day.json"; then
    echo "semantic check failed for $day (NBM packing/layout changed?)" >&2
    rm -f "$out" "$DL/check/$day.json"; exit 1
  fi
  got_sha="$(sha256sum "$out" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$day" "$off" "$len" "$got_sha" "$url" >> "$MANIFEST_TMP"
  echo "ok $day $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("nbits=%d distinct=%d zero=%.4f top=%d:%.4f mean=%.2f" % (d["nbits"],d["distinct_codes"],d["zero_fraction"],d["top_code"],d["top_code_fraction"],d["mean_code"]))' "$DL/check/$day.json") sha256=$got_sha"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed day(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $((n + n_missing)) -eq $EXPECTED_DAYS ]] || { echo "plan has $((n + n_missing)) grid days, expected $EXPECTED_DAYS" >&2; exit 1; }
mv "$MANIFEST_TMP" "$DL/messages.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID messages=$n missing=$n_missing bytes_on_disk=$total_bytes"
