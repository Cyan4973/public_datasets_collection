#!/usr/bin/env bash
# Fetch the DWD ICON global GRIB2 fields of two convection-level height diagnostics,
# HTOP_DC (top of dry convection) and HBAS_CON (convective cloud base), for the ICON runs
# currently retained on opendata.dwd.de (a rolling window of about four 6-hourly runs):
# forecast steps 0 .. +180 h every 12 h for the 00/12 UTC runs and 0 .. +120 h every 12 h
# for the 06/18 UTC runs.
#
# HTOP_DC is packed with R = per-field minimum, so its integer codes sit on different
# lattices in different files. Before downloading, the first 1 KiB (sections 0-6) of every
# candidate HTOP_DC file is read with a range request; only the files whose R equals the
# modal R of the window are fetched (one code lattice per series). HBAS_CON must have
# R = -500, E = -2, D = 0 in every file.
#
# The server keeps only the latest runs, so the exact objects can NOT be re-fetched later.
# Runs are discovered from the nginx listing at run time, every fetched file is validated
# semantically (full GRIB2 + CCSDS decode, pinned layout, non-degenerate field), and the
# result is pinned in $DL/sources.tsv (URL, size, sha256). build.sh / verify.sh use only
# those pinned files. Once sources.tsv is complete, a re-run only re-checks the pinned files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="dwd_icon_global_nwp_convection_level_heights_codes_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/icon_conv.py"
BASE="https://opendata.dwd.de/weather/nwp/v1/m/icon/p"
PARAMS="HTOP_DC HBAS_CON"
UA="openzl-public-datasets-dwd-icon-conv-download/1.0"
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
  while IFS=$'\t' read -r param run step url size sha local rest; do
    [[ "$param" == "param" || -z "$param" ]] && continue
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

# Liveness: the run listings must answer.
for p in $PARAMS; do
  curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -o /dev/null --user-agent "$UA" "$BASE/$p/r/" \
    || { echo "DWD open data listing not reachable: $BASE/$p/r/" >&2; exit 1; }
done

fetch_listings() {
  rm -rf "$DL/listings"
  mkdir -p "$DL/listings/hdr"
  local p enc tag
  for p in $PARAMS; do
    curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --user-agent "$UA" -o "$DL/listings/${p}_runs.html" "$BASE/$p/r/"
    for enc in $(grep -oE 'href="[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}%3A00/"' "$DL/listings/${p}_runs.html" | sed -E 's/^href="//; s/\/"$//' | sort -u); do
      tag="$(echo "$enc" | sed -E 's/^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}).*/\1\2\3\4/')"
      curl -fsSL --retry 5 --retry-delay 5 --max-time 120 --user-agent "$UA" \
        -o "$DL/listings/${p}_run_$tag.html" "$BASE/$p/r/$enc/s/" || echo "listing failed for $p run $enc (rolled off?)"
    done
  done
}

# fetch_header URL OUT -> 0 ok, 4 gone, 3 failure. First 1 KiB = GRIB2 sections 0..6.
fetch_header() {
  local url="$1" out="$2" code rc=0
  code="$(curl -fsS -L -r 0-1023 --retry 5 --retry-delay 5 --max-time 60 --user-agent "$UA" \
    -o "$out" -w '%{http_code}' "$url")" || rc=$?
  if [[ "$code" == 404 || "$code" == 410 ]]; then rm -f "$out"; return 4; fi
  if [[ $rc -eq 0 && ( "$code" == 206 || "$code" == 200 ) && -s "$out" ]]; then
    head -c 1024 "$out" > "$out.tmp" && mv "$out.tmp" "$out"; return 0
  fi
  echo "  header fetch failed http=$code curl_rc=$rc $url"; rm -f "$out"; return 3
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
  plan_out="$(python3 -I -B "$PARSER" plan "$DL/listings" "$DL/candidates.tsv")"
  echo "$plan_out"
  chosen="$(echo "$plan_out" | sed -nE 's/.* chosen=([0-9]+) .*/\1/p')"
  pending="$(echo "$plan_out" | sed -nE 's/.* pending_newer=([0-9]+) .*/\1/p')"
  if [[ "$chosen" -lt $WANT_RUNS && "$pending" -gt 0 && $waited -lt $MAX_WAIT_S ]]; then
    echo "[$(date -Is)] a newer run is still being published; waiting ${WAIT_STEP_S}s (waited ${waited}s)"
    sleep $WAIT_STEP_S; waited=$((waited + WAIT_STEP_S)); round=$((round - 1)); continue
  fi
  if [[ "$chosen" -lt $MIN_RUNS ]]; then echo "only $chosen complete runs listed (need >= $MIN_RUNS)" >&2; exit 1; fi

  # HTOP_DC header census (range requests) -> modal-R selection
  gone=0; hfail=0
  while IFS=$'\t' read -r param run step url size local; do
    [[ "$param" != "HTOP_DC" ]] && continue
    rc=0; fetch_header "$url" "$DL/listings/hdr/$local.hdr" < /dev/null || rc=$?
    if [[ $rc -eq 4 ]]; then echo "run $run rolled off (404 on header of $local)"; gone=1; break; fi
    if [[ $rc -ne 0 ]]; then hfail=$((hfail + 1)); fi
  done < "$DL/candidates.tsv"
  if [[ $gone -eq 1 ]]; then echo "re-planning"; continue; fi
  if [[ $hfail -gt 0 ]]; then echo "[$(date -Is)] $hfail header request(s) failed; re-run download.sh" >&2; exit 1; fi
  python3 -I -B "$PARSER" select "$DL/candidates.tsv" "$DL/listings/hdr" "$DL/plan.tsv" "$DL/htop_dc_header_census.tsv"

  gone_runs=""
  failed=0
  while IFS=$'\t' read -r param run step url size local rhex; do
    [[ "$param" == "param" || -z "$param" ]] && continue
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

  # Semantic validation of every planned file: full GRIB2 + CCSDS decode, pinned layout,
  # pinned/selected reference value, non-degenerate field.
  rows="$DL/sources.tsv.tmp"
  printf 'param\trun\tstep_h\turl\tsize\tsha256\tlocal_name\tR_hex\tR\tE\tD\tdistinct_codes\ttop_code\ttop_code_share\tzero_code_share\tdownloaded_utc\n' > "$rows"
  bad=0
  while IFS=$'\t' read -r param run step url size local rhex; do
    [[ "$param" == "param" || -z "$param" ]] && continue
    out="$DL/grib/$local"
    if ! python3 -I -B "$PARSER" check "$param" "$out" "$run" "$step" "$rhex" > "$out.check.json" < /dev/null; then
      echo "semantic check failed for $local; deleting it"; rm -f "$out" "$out.check.json"; bad=$((bad + 1)); continue
    fi
    python3 -I -B -c '
import json, sys
d = json.load(open(sys.argv[1]))
a = sys.argv
if d["size"] != int(a[7]):
    sys.exit("size changed")
print("\t".join([a[2], a[3], a[4], a[5], str(d["size"]), d["sha256"], a[6], d["R_hex"], repr(d["R"]), str(d["E"]),
                 str(d["D"]), str(d["distinct_codes"]), str(d["top_code"]), "%.6f" % d["top_code_share"],
                 "%.6f" % d["zero_code_share"], a[8]]))
' "$out.check.json" "$param" "$run" "$step" "$url" "$local" "$size" "$(date -u -r "$out" +%Y-%m-%dT%H:%M:%SZ)" >> "$rows" < /dev/null
    echo "ok $local $(python3 -I -B -c 'import json,sys;d=json.load(open(sys.argv[1]));print("R=%r E=%d distinct=%d top=%d share=%.4f zero=%.4f" % (d["R"],d["E"],d["distinct_codes"],d["top_code"],d["top_code_share"],d["zero_code_share"]))' "$out.check.json")"
    rm -f "$out.check.json"
  done < "$DL/plan.tsv"
  if [[ $bad -gt 0 ]]; then echo "$bad file(s) failed validation; re-planning"; rm -f "$rows"; continue; fi
  mv "$rows" "$DL/sources.tsv"
  break
done

# Drop files that are no longer part of the pinned set.
for f in "$DL/grib/"*; do
  [[ -e "$f" ]] || continue
  name="${f##*/}"
  if ! awk -F'\t' -v n="$name" 'NR>1 && $7==n {found=1} END {exit !found}' "$DL/sources.tsv"; then
    echo "removing unpinned $name"; rm -f "$f"
  fi
done

n="$(($(wc -l < "$DL/sources.tsv") - 1))"
runs="$(awk -F'\t' 'NR>1 {print $2}' "$DL/sources.tsv" | sort -u | tr '\n' ' ')"
per="$(awk -F'\t' 'NR>1 {c[$1]++} END {for (k in c) printf "%s=%d ", k, c[k]}' "$DL/sources.tsv")"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$n ($per) runs=$runs bytes_on_disk=$(du -sb "$DL" | awk '{print $1}')"
