#!/usr/bin/env bash
# Fetch the NOAA HRRR CONUS 'TCDC:entire atmosphere:anl' GRIB2 messages (t18z wrfsfcf00,
# every 4th day from 2024-01-01, 92 days) from the public NODD bucket s3://noaa-hrrr-bdp-pds
# by HTTP range GET, using the byte ranges pinned in scripts/plan.tsv. For every day the
# .idx (~9 KB) is fetched too and must still give the pinned offset and length for the
# exact 'TCDC:entire atmosphere:anl' line (never selected by message number).
# Each message must have the pinned size, start with 'GRIB', end with '7777', match the
# pinned sha256 (where pinned), and fully decode with the pinned layout (centre 7, grid
# 3.30 1799x1059 scan 0x40, product 4.0 cat 6 / param 1 / surface 10, DRS 5.3 with
# R=0 E=0 D=0, missing-value management 0, order-2 differencing, no bitmap, codes 0..100).
# Plan rows marked 'missing' (file absent upstream at pin time) are skipped, never
# substituted with another day or cycle.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_hrrr_conus_tcdc_entire_atmosphere_pct_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/hrrr_tcdc_grib2.py"
BASE="https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
UA="openzl-public-datasets-hrrr-download/1.0"

mkdir -p "$DL/grib" "$DL/idx" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first day's GRIB2 file.
first_day="$(awk -F'\t' 'NR>1 && $2!="missing"{print $1; exit}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/hrrr.$first_day/conus/hrrr.t18z.wrfsfcf00.grib2" \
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
n_missing=0
failed=0
while IFS=$'\t' read -r day off len sha; do
  [[ "$day" == "date" || -z "$day" || "$day" == \#* ]] && continue
  if [[ "$off" == "missing" ]]; then
    echo "skip $day (missing upstream when pinned; dropped, not substituted)"
    n_missing=$((n_missing + 1)); continue
  fi
  n=$((n + 1))
  url="$BASE/hrrr.$day/conus/hrrr.t18z.wrfsfcf00.grib2"
  idx="$DL/idx/$day.idx"
  out="$DL/grib/$day.grib2"

  # 1) .idx must still point at the pinned byte range of 'TCDC:entire atmosphere:anl'.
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

  # 2) Range GET of exactly the TCDC entire-atmosphere message.
  if valid_msg "$out" "$len" "$sha"; then
    echo "cache_hit $day"
  else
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

  # 3) Semantic validation: full decode with the pinned layout asserted.
  if ! python3 -I "$PARSER" check "$out" "$day" > "$DL/check/$day.json"; then
    echo "semantic check failed for $day (HRRR packing/layout changed?)" >&2
    rm -f "$out" "$DL/check/$day.json"; exit 1
  fi
  got_sha="$(sha256sum "$out" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$day" "$off" "$len" "$got_sha" "$url" >> "$MANIFEST_TMP"
  echo "ok $day $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("nbits=%d groups=%d distinct=%d clear=%.4f overcast=%.4f top=%d:%.4f" % (d["nbits"],d["ngroups"],d["distinct_codes"],d["zero_fraction"],d["overcast_fraction"],d["top_code"],d["top_code_fraction"]))' "$DL/check/$day.json") sha256=$got_sha"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed day(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $((n + n_missing)) -eq 92 ]] || { echo "plan has $((n + n_missing)) grid days, expected 92" >&2; exit 1; }
mv "$MANIFEST_TMP" "$DL/messages.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID messages=$n missing=$n_missing bytes_on_disk=$total_bytes"
