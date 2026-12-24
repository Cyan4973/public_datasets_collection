#!/usr/bin/env bash
# Fetch the 72 NOAA RTMA 2.5 km CONUS surface visibility analysis messages
# ('VIS:surface:anl' of rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp, 12 UTC, 1st and 15th of
# every month 2024-01 .. 2026-12) from the public NODD bucket s3://noaa-rtma-pds by
# HTTP range GET. Whole ~84 MB files are never fetched.
# For every date the .idx (~660 B) is re-fetched and parsed: the VIS line is located
# by name (never a hardcoded message number) and must still give the byte range pinned
# in scripts/plan.tsv (offset, length = next offset - offset = 6,553,877).
# Range transfers resume: curl's -C - cannot be combined with -r, so a partial
# .part file of N bytes is continued with a range starting at offset+N, appended,
# with stall-based abort (--speed-limit/--speed-time) and no hard --max-time.
# Each message must have the pinned size, start with 'GRIB', end with '7777', match the
# pinned sha256 (all 72 are pinned in scripts/plan.tsv) and fully decode with the pinned layout (grid 3.30
# 2345x1597 scan 0x40, product 4.0 19/0 surface anl, DRS 5.0 R=1 E=0 D=0 nbits=14,
# bitmap indicator 255, exactly 3,744,965 codes, max <= 15999).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_rtma2p5_conus_surface_visibility_anl_codes_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/rtma_vis_grib2.py"
BASE="https://noaa-rtma-pds.s3.amazonaws.com"
OBJ="rtma2p5.t12z.2dvaranl_ndfd.grb2_wexp"
UA="openzl-public-datasets-rtma-vis-download/1.0"
EXPECTED=72
MSG_LEN=6553877

mkdir -p "$DL/grib" "$DL/idx" "$DL/check" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first date's file.
first_day="$(awk -F'\t' 'NR==2{print $1}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" \
  "$BASE/rtma2p5.$first_day/$OBJ" \
  || { echo "bucket not reachable for $first_day" >&2; exit 1; }

valid_msg() {  # file sha -> 0 if size/magic/sha OK
  local f="$1" sha="$2"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$MSG_LEN" ]] || return 1
  [[ "$(head -c 4 "$f")" == "GRIB" ]] || return 1
  [[ "$(tail -c 4 "$f")" == "7777" ]] || return 1
  [[ "$(sha256sum "$f" | awk '{print $1}')" == "$sha" ]] || return 1
  return 0
}

MANIFEST_TMP="$DL/messages.tsv.tmp"
printf 'date\trequested\toffset\tlength\tmsgno\tsha256\tcap_fraction\turl\n' > "$MANIFEST_TMP"
n=0
failed=0
while IFS=$'\t' read -r day req off len msgno sha; do
  [[ "$day" == "date" || -z "$day" ]] && continue
  n=$((n + 1))
  url="$BASE/rtma2p5.$day/$OBJ"
  idx="$DL/idx/$day.idx"
  out="$DL/grib/$day.grib2"
  [[ "$len" == "$MSG_LEN" && "$off" =~ ^[0-9]+$ ]] || { echo "bad plan row for $day" >&2; exit 1; }
  [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || { echo "plan row for $day has no pinned sha256 ('$sha'); re-pin scripts/plan.tsv" >&2; exit 1; }

  # 1) .idx: locate VIS by name; must still point at the pinned byte range.
  if ! curl -fsS --retry 10 --retry-delay 5 --max-time 120 --user-agent "$UA" -o "$idx.part" "$url.idx"; then
    if [[ -s "$idx" ]]; then
      echo "  idx refetch failed for $day, using cached copy"
    else
      echo "FAILED idx $day"; rm -f "$idx.part"; failed=$((failed + 1)); continue
    fi
  else
    mv "$idx.part" "$idx"
  fi
  if ! got="$(python3 -I "$PARSER" pick-idx "$idx" "$day")"; then
    echo "FAILED idx parse $day"; rm -f "$idx"; failed=$((failed + 1)); continue
  fi
  if [[ "$got" != "$off $len $msgno" ]]; then
    echo "idx for $day gives '$got', pinned '$off $len $msgno' (upstream file changed; re-run discover.sh)" >&2
    exit 1
  fi

  # 2) Resumable range GET of exactly the VIS message.
  if valid_msg "$out" "$sha"; then
    echo "cache_hit $day"
  else
    rm -f "$out"
    ok=0
    for attempt in 1 2 3 4 5; do
      have=0
      [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
      if (( have > MSG_LEN )); then rm -f "$out.part"; have=0; fi
      if (( have < MSG_LEN )); then
        if ! curl -fsS --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
            --user-agent "$UA" -r "$((off + have))-$((off + MSG_LEN - 1))" "$url" >> "$out.part"; then
          echo "  curl failed/stalled attempt=$attempt day=$day have=$(stat -c %s "$out.part" 2>/dev/null || echo 0)"
          sleep $((attempt * 5)); continue
        fi
      fi
      if valid_msg "$out.part" "$sha"; then
        mv "$out.part" "$out"; ok=1; break
      fi
      echo "  invalid payload attempt=$attempt day=$day size=$(stat -c %s "$out.part") head=$(head -c 8 "$out.part" | tr -c '[:print:]' '.')"
      rm -f "$out.part"
      sleep $((attempt * 5))
    done
    if [[ $ok -ne 1 ]]; then echo "FAILED $day"; failed=$((failed + 1)); continue; fi
  fi

  # 3) Semantic validation: full decode with the pinned layout asserted.
  if ! python3 -I "$PARSER" check "$out" "$day" > "$DL/check/$day.json"; then
    echo "semantic check failed for $day (RTMA packing/layout changed?)" >&2
    rm -f "$out" "$DL/check/$day.json"; exit 1
  fi
  got_sha="$(sha256sum "$out" | awk '{print $1}')"
  cap="$(python3 -I -c 'import json,sys;print("%.6f" % json.load(open(sys.argv[1]))["cap_fraction"])' "$DL/check/$day.json")"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$day" "$req" "$off" "$len" "$msgno" "$got_sha" "$cap" "$url" >> "$MANIFEST_TMP"
  echo "ok $day $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("max=%d distinct=%d cap15999=%.4f lt1km=%.4f" % (d["code_max"],d["distinct_codes"],d["cap_fraction"],d["below_1km_fraction"]))' "$DL/check/$day.json") sha256=$got_sha"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed day(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq $EXPECTED ]] || { echo "plan has $n days, expected $EXPECTED" >&2; exit 1; }
mv "$MANIFEST_TMP" "$DL/messages.tsv"
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID messages=$n bytes_on_disk=$total_bytes"
