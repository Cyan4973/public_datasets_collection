#!/usr/bin/env bash
# Fetch the DWD ICON global "WW" (significant weather, WMO 4677 ww code) GRIB2 fields of
# the ICON runs currently retained on opendata.dwd.de (a rolling window of about four
# 6-hourly runs / 24 h): forecast steps +12 h .. +180 h every 12 h for the 00/12 UTC runs
# and +12 h .. +120 h every 12 h for the 06/18 UTC runs (step 0 excluded).
#
# The server keeps only the latest runs, so the exact objects can NOT be re-fetched later.
# This script therefore discovers runs from the nginx listing at run time, downloads the
# planned files, validates every file semantically (full GRIB2 + CCSDS decode with the
# pinned ICON-global WW layout and the DWD WW code set), and pins the result in
# $DL/sources.tsv (URL, size, sha256). build.sh and verify.sh use only those pinned files.
# Once sources.tsv is complete, re-running this script only re-checks the pinned files.
#
# Runs still being published are waited for (up to MAX_WAIT_S); a run that rolls off
# mid-download is dropped and the plan is recomputed. At least MIN_RUNS complete,
# consecutive runs are required; at most 4 (the most recent complete ones) are kept.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dwd_icon_global_nwp_significant_weather_ww_codes_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/icon_ww.py"
BASE="https://opendata.dwd.de/weather/nwp/v1/m/icon/p/WW/r/"
UA="openzl-public-datasets-dwd-icon-ww-download/1.0"
MIN_RUNS=3
WANT_RUNS=4
MAX_ROUNDS=6
MAX_WAIT_S=7200
WAIT_STEP_S=300

mkdir -p "$DL/grib" "$DL/listings" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$PARSER" selftest

# ---- already pinned? -------------------------------------------------------------------
if [[ -s "$DL/sources.tsv" ]]; then
  ok=1
  while IFS=$'\t' read -r run step url size sha local rest; do
    [[ "$run" == "run" || -z "$run" ]] && continue
    f="$DL/grib/$local"
    if [[ ! -f "$f" || "$(stat -c %s "$f")" != "$size" || "$(sha256sum "$f" | awk '{print $1}')" != "$sha" ]]; then
      echo "pinned file missing or changed: $local"; ok=0; break
    fi
  done < "$DL/sources.tsv"
  if [[ $ok -eq 1 ]]; then
    echo "[$(date -Is)] pinned set already complete ($(($(wc -l < "$DL/sources.tsv") - 1)) files); nothing to fetch"
    exit 0
  fi
  echo "pinned set incomplete; the upstream window has probably moved on, re-planning from the live listing"
  mv "$DL/sources.tsv" "$DL/sources.tsv.stale.$RUN_TS"
fi

# Liveness: the run listing must answer.
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -o /dev/null --user-agent "$UA" "$BASE" \
  || { echo "DWD open data listing not reachable: $BASE" >&2; exit 1; }

fetch_listings() {
  rm -f "$DL/listings/"*.html
  curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --user-agent "$UA" -o "$DL/listings/runs.html" "$BASE"
  local enc tag
  for enc in $(grep -oE 'href="[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}%3A00/"' "$DL/listings/runs.html" | sed -E 's/^href="//; s/\/"$//' | sort -u); do
    tag="$(echo "$enc" | sed -E 's/^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}).*/\1\2\3\4/')"
    curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --user-agent "$UA" \
      -o "$DL/listings/run_$tag.html" "$BASE$enc/s/" || echo "listing failed for run $enc (rolled off?)"
  done
}

# fetch_file URL OUT SIZE -> 0 ok, 4 gone (HTTP 404/410), 3 other failure (partial kept)
fetch_file() {
  local url="$1" out="$2" size="$3" code rc attempt
  for attempt in 1 2 3; do
    if [[ -f "$out.part" && "$(stat -c %s "$out.part")" -ge "$size" ]]; then rm -f "$out.part"; fi
    rc=0
    code="$(curl -fsS -L -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
      --user-agent "$UA" -o "$out.part" -w '%{http_code}' "$url")" || rc=$?
    if [[ "$code" == 404 || "$code" == 410 ]]; then rm -f "$out.part"; return 4; fi
    if [[ $rc -eq 0 && ( "$code" == 200 || "$code" == 206 ) && "$(stat -c %s "$out.part")" == "$size" ]]; then
      mv "$out.part" "$out"; return 0
    fi
    echo "  attempt=$attempt http=$code curl_rc=$rc have=$(stat -c %s "$out.part" 2>/dev/null || echo 0)/$size $url"
    if [[ -f "$out.part" && "$(stat -c %s "$out.part")" -gt "$size" ]]; then rm -f "$out.part"; fi
    sleep $((attempt * 10))
  done
  return 3
}

waited=0
round=0
while true; do
  round=$((round + 1))
  if [[ $round -gt $MAX_ROUNDS ]]; then echo "giving up after $MAX_ROUNDS planning rounds" >&2; exit 1; fi
  fetch_listings
  plan_out="$(python3 -I -B "$PARSER" plan "$DL/listings" "$DL/plan.tsv")"
  echo "$plan_out"
  chosen="$(echo "$plan_out" | sed -nE 's/.* chosen=([0-9]+) .*/\1/p')"
  pending="$(echo "$plan_out" | sed -nE 's/.* pending_newer=([0-9]+) .*/\1/p')"
  if [[ "$chosen" -lt $WANT_RUNS && "$pending" -gt 0 && $waited -lt $MAX_WAIT_S ]]; then
    echo "[$(date -Is)] a newer run is still being published; waiting ${WAIT_STEP_S}s (waited ${waited}s)"
    sleep $WAIT_STEP_S; waited=$((waited + WAIT_STEP_S)); round=$((round - 1)); continue
  fi
  if [[ "$chosen" -lt $MIN_RUNS ]]; then echo "only $chosen complete runs listed (need >= $MIN_RUNS)" >&2; exit 1; fi

  gone_runs=""
  failed=0
  while IFS=$'\t' read -r run step url size local; do
    [[ "$run" == "run" || -z "$run" ]] && continue
    [[ " $gone_runs " == *" $run "* ]] && continue
    out="$DL/grib/$local"
    if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" ]]; then echo "cache_hit $local"; continue; fi
    rm -f "$out"
    rc=0; fetch_file "$url" "$out" "$size" < /dev/null || rc=$?
    if [[ $rc -eq 4 ]]; then echo "run $run rolled off (404 on $local)"; gone_runs="$gone_runs $run"; continue; fi
    if [[ $rc -ne 0 ]]; then echo "FAILED $url"; failed=$((failed + 1)); continue; fi
    echo "got $local $size"
  done < "$DL/plan.tsv"
  if [[ $failed -gt 0 ]]; then echo "[$(date -Is)] $failed file(s) failed; re-run download.sh to resume" >&2; exit 1; fi
  if [[ -n "$gone_runs" ]]; then echo "re-planning without:$gone_runs"; continue; fi

  # Semantic validation of every planned file: full GRIB2 + CCSDS decode, layout, code set.
  rows="$DL/sources.tsv.tmp"
  printf 'run\tstep_h\turl\tsize\tsha256\tlocal_name\tE\tdistinct_codes\tmax_code\tmax_code_share\tdownloaded_utc\n' > "$rows"
  bad=0
  while IFS=$'\t' read -r run step url size local; do
    [[ "$run" == "run" || -z "$run" ]] && continue
    out="$DL/grib/$local"
    if ! python3 -I -B "$PARSER" check "$out" "$run" "$step" > "$out.check.json" < /dev/null; then
      echo "semantic check failed for $local; deleting it"; rm -f "$out" "$out.check.json"; bad=$((bad + 1)); continue
    fi
    python3 -I -B -c '
import json, sys
d = json.load(open(sys.argv[1]))
if d["size"] != int(sys.argv[6]):
    sys.exit("size changed")
print("\t".join([sys.argv[2], sys.argv[3], sys.argv[4], str(d["size"]), d["sha256"], sys.argv[5],
                 str(d["E"]), str(d["distinct_codes"]), str(d["max_code"]), "%.6f" % d["max_code_share"], sys.argv[7]]))
' "$out.check.json" "$run" "$step" "$url" "$local" "$size" "$(date -u -r "$out" +%Y-%m-%dT%H:%M:%SZ)" >> "$rows" < /dev/null
    echo "ok $local $(python3 -I -B -c 'import json,sys;d=json.load(open(sys.argv[1]));print("E=%d distinct=%d top=%d share=%.4f" % (d["E"],d["distinct_codes"],d["max_code"],d["max_code_share"]))' "$out.check.json")"
    rm -f "$out.check.json"
  done < "$DL/plan.tsv"
  if [[ $bad -gt 0 ]]; then echo "$bad file(s) failed validation; re-planning"; rm -f "$rows"; continue; fi
  mv "$rows" "$DL/sources.tsv"
  break
done

# Drop files of runs that are no longer part of the pinned set.
for f in "$DL/grib/"*; do
  [[ -e "$f" ]] || continue
  name="${f##*/}"
  if ! awk -F'\t' -v n="$name" 'NR>1 && $6==n {found=1} END {exit !found}' "$DL/sources.tsv"; then
    echo "removing unpinned $name"; rm -f "$f"
  fi
done

n="$(($(wc -l < "$DL/sources.tsv") - 1))"
runs="$(awk -F'\t' 'NR>1 {print $1}' "$DL/sources.tsv" | sort -u | tr '\n' ' ')"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n runs=$runs bytes_on_disk=$(du -sb "$DL" | awk '{print $1}')"
