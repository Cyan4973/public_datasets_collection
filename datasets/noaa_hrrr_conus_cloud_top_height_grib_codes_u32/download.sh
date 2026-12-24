#!/usr/bin/env bash
# Fetch the 144 NOAA HRRR CONUS 'HGT:cloud top:anl' GRIB2 messages (t00z wrfsfcf00,
# 1st and 15th of every month 2021-01 .. 2026-12, HRRR v4) from the public NODD
# bucket s3://noaa-hrrr-bdp-pds by HTTP range GET. For every date the .idx (~9 KB) is
# fetched and parsed (message offset; length = next line's offset - offset) and must
# reproduce the byte range pinned in scripts/plan.tsv (offsets drift between files,
# so they are never hard-coded). Each message must have that size, start with
# 'GRIB', end with '7777', carry a matching section-0 length, match the pinned sha256
# where pinned, and fully decode with the pinned layout (grid 3.30 1799x1059, product
# HGT at cloud top f00, DRS 5.3 with E=-3 D=0, order-2 differencing, bitmap
# indicator 0 with popcount == section-5 npts == decoded count).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_hrrr_conus_cloud_top_height_grib_codes_u32"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/hrrr_grib2.py"
BASE="https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
UA="openzl-public-datasets-hrrr-download/1.0"
EXPECTED=144

mkdir -p "$DL/grib" "$DL/idx" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first date's GRIB2 file.
first_day="$(awk -F'\t' 'NR==2{print $1}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/hrrr.$first_day/conus/hrrr.t00z.wrfsfcf00.grib2" \
  || { echo "bucket not reachable for $first_day" >&2; exit 1; }

valid_msg() {  # file length sha  -> 0 if size/magic/section-0 length/sha OK
  local f="$1" len="$2" sha="$3"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$len" ]] || return 1
  [[ "$(head -c 4 "$f")" == "GRIB" ]] || return 1
  [[ "$(tail -c 4 "$f")" == "7777" ]] || return 1
  [[ "$(od -An -tu1 -j8 -N8 -v "$f" | awk '{v=0; for(i=1;i<=NF;i++) v=v*256+$i; print v}')" == "$len" ]] || return 1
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
  url="$BASE/hrrr.$day/conus/hrrr.t00z.wrfsfcf00.grib2"
  idx="$DL/idx/$day.idx"
  out="$DL/grib/$day.grib2"

  # 1) .idx must still point at the pinned byte range.
  if ! { [[ -s "$idx" ]] && python3 -I "$PARSER" pick-idx "$idx" "$day" > /dev/null 2>&1; }; then
    if ! curl -fsSL --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" -o "$idx.part" "$url.idx"; then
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

  # 2) Range GET of exactly the HGT:cloud top:anl message.
  if valid_msg "$out" "$len" "$sha"; then
    echo "cache_hit $day"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3; do
      rm -f "$out.part"
      if curl -fsSL --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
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
  echo "ok $day $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("R=%.3f npts=%d nbits=%d extra=%d max=%d distinct=%d above65535=%.4f" % (d["R"],d["npts"],d["nbits"],d["extra_octets"],d["code_max"],d["distinct_codes"],d["share_above_65535"]))' "$DL/check/$day.json") sha256=$got_sha"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed date(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq $EXPECTED ]] || { echo "plan has $n dates, expected $EXPECTED" >&2; exit 1; }
mv "$MANIFEST_TMP" "$DL/messages.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID messages=$n bytes_on_disk=$total_bytes"
