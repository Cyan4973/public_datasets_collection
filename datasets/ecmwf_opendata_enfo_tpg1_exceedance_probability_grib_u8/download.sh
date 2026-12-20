#!/usr/bin/env bash
# Fetch the ENS probability message tpg1 (P[24 h total precipitation > 1 mm]),
# window 0-24 h, of every 00z and 12z ECMWF IFS ENS run in the open-data
# 0p4-beta stream from 2023-01-18 00z to 2023-06-27 00z, from the public AWS
# Open Data bucket s3://ecmwf-forecasts (eu-central-1).
#
# Per run: GET the JSON-lines .index (~330 KB) of the *-240h-enfo-ep file, pick
# the single param=tpg1 / step="0-24" line (must have _length 406133), then
# range-GET exactly that one message. The 800+ MB ep files are never fetched
# whole. Runs whose .index is absent (HTTP 404) are skipped and logged in
# missing_runs.tsv (never substituted); S3 "SlowDown" 503s are retried with
# back-off and requests are paced; any run still failing with a transient
# error makes the script exit non-zero so a re-run resumes.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PARSER="$RECIPE_DIR/scripts/grib2_tpg1.py"
# Canonical S3 endpoint and the CloudFront distribution listed for this bucket in the
# AWS Open Data Registry entry (same objects). Attempts alternate between them.
BASE="https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"
CDN="https://d2zvc0wgha4k2l.cloudfront.net"
START="2023-01-18"   # first day present in the bucket (00z and 12z)
END="2023-06-27"     # only the 00z run of this day: from 12z (IFS 48r1) open data is CCSDS (template 5.42)
MSG_LEN=406133
MIN_RUNS=280         # of 321 runs in the window; fewer present runs is treated as a broken pull
PACE=2               # seconds between requests (the bucket answers bursts with 503 SlowDown)
UA="openzl-public-datasets-ecmwf-opendata-download/1.0"

mkdir -p "$DL/index" "$DL/grib" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID window=${START}T00..${END}T00"

# fetch_range KEY OUT FIRST LAST -> 0 ok, 4 not found (404), 3 persistent transient failure.
# Range GET of bytes FIRST..LAST into OUT. Truncated transfers are resumed: the next
# attempt requests only the missing tail and appends it. Each piece must be answered
# 206 with a matching Content-Range start; attempts alternate CloudFront and S3.
fetch_range() {
  local key="$1" out="$2" first="$3" last="$4" attempt code delay url have start crc hdr cr
  local want=$(( last - first + 1 ))
  rm -f "$out.part"; : > "$out.part"
  for attempt in $(seq 1 20); do
    have="$(stat -c %s "$out.part")"
    if (( have == want )); then mv "$out.part" "$out"; return 0; fi
    if (( have > want )); then : > "$out.part"; have=0; fi
    start=$(( first + have ))
    if (( attempt % 2 )); then url="$CDN/$key"; else url="$BASE/$key"; fi
    hdr="$out.hdr"
    crc=0
    code="$(curl --globoff --silent --show-error --location --range "$start-$last" \
      --retry 10 --retry-delay 5 \
      --max-filesize 1000000 --max-time 300 --speed-limit 1024 --speed-time 60 --user-agent "$UA" \
      --dump-header "$hdr" --output "$out.piece" --write-out '%{http_code}' "$url")" || crc=$?
    cr="$(tr -d '\r' < "$hdr" 2>/dev/null | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1)"
    rm -f "$hdr"
    if [[ "$code" == 206 && "$cr" == "$start-"* && -s "$out.piece" && "$(head -c 5 "$out.piece")" != "<?xml" ]]; then
      cat "$out.piece" >> "$out.part"
      rm -f "$out.piece"
      have="$(stat -c %s "$out.part")"
      if (( have == want )); then mv "$out.part" "$out"; return 0; fi
      echo "  partial attempt=$attempt curl_rc=$crc have=$have/$want url=$url"
      sleep 2
      continue
    fi
    rm -f "$out.piece"
    if [[ "$code" == 404 ]]; then rm -f "$out.part"; return 4; fi
    delay=$(( attempt * 5 )); (( delay > 60 )) && delay=60
    echo "  retry attempt=$attempt http=$code curl_rc=$crc content_range=${cr:-none} sleep=${delay}s url=$url"
    sleep "$delay"
  done
  rm -f "$out.part"
  return 3
}

# fetch KEY OUT -> 0 ok, 4 not found (404), 3 persistent transient failure (small whole objects).
fetch() {
  local key="$1" out="$2" attempt code delay url crc
  for attempt in 1 2 3 4 5 6 7 8 9 10 11 12; do
    rm -f "$out.part"
    if (( attempt % 2 )); then url="$CDN/$key"; else url="$BASE/$key"; fi
    crc=0
    code="$(curl --globoff --silent --show-error --location \
      --retry 10 --retry-delay 5 \
      --max-filesize 2000000 --max-time 300 --speed-limit 1024 --speed-time 60 --user-agent "$UA" \
      --output "$out.part" --write-out '%{http_code}' "$url")" || crc=$?
    if [[ "$code" == 200 && $crc -eq 0 ]]; then
      mv "$out.part" "$out"; return 0
    fi
    if [[ "$code" == 404 ]]; then rm -f "$out.part"; return 4; fi
    delay=$(( attempt * 5 )); (( delay > 60 )) && delay=60
    echo "  retry attempt=$attempt http=$code curl_rc=$crc sleep=${delay}s url=$url"
    sleep "$delay"
  done
  rm -f "$out.part"
  return 3
}

MISSING="$DL/missing_runs.tsv"
printf 'run_id\treason\n' > "$MISSING"
transient=0
present=0
d="$START"
end_ymd="$(date -d "$END" +%Y%m%d)"
while [[ "$(date -d "$d" +%Y%m%d)" -le "$end_ymd" ]]; do
  ymd="$(date -d "$d" +%Y%m%d)"
  d="$(date -d "$d + 1 day" +%Y-%m-%d)"
  for hh in 00 12; do
    if [[ "$ymd" == "$end_ymd" && "$hh" == 12 ]]; then continue; fi   # 48r1 / CCSDS from here
    run="${ymd}_${hh}z"
    stem="$ymd/${hh}z/0p4-beta/enfo/${ymd}${hh}0000-240h-enfo-ep"
    idx="$DL/index/$run.index"
    grib="$DL/grib/$run.grib2"

    if [[ -s "$grib" && -s "$idx" ]] && python3 -I "$PARSER" check "$grib" "$ymd" "$hh" >/dev/null 2>&1; then
      echo "cache_hit $run"
      present=$((present + 1))
      continue
    fi

    if [[ ! -s "$idx" ]] || ! python3 -I "$PARSER" pick-index "$idx" "$ymd" "$hh" >/dev/null 2>&1; then
      rc=0; fetch "$stem.index" "$idx" || rc=$?
      if [[ $rc -eq 4 ]]; then
        echo "missing $run index HTTP 404"; printf '%s\tindex_http_404\n' "$run" >> "$MISSING"; sleep "$PACE"; continue
      elif [[ $rc -ne 0 ]]; then
        echo "TRANSIENT $run index fetch failed after retries"; transient=$((transient + 1)); continue
      fi
      sleep "$PACE"
    fi
    # Semantic validation of the index (JSON lines, exactly one tpg1 / 0-24 line, _length 406133).
    # A failing index (e.g. an error body) is discarded and the run fails so a re-run retries it.
    if ! python3 -I "$PARSER" pick-index "$idx" "$ymd" "$hh" > "$idx.pick"; then
      echo "INVALID $run index: $(head -c 120 "$idx" | tr -c '[:print:]' '.')"
      rm -f "$idx" "$idx.pick"; transient=$((transient + 1)); continue
    fi
    read -r offset length < "$idx.pick"; rm -f "$idx.pick"
    [[ "$length" = "$MSG_LEN" ]] || { echo "unexpected length $length for $run" >&2; exit 1; }
    last=$((offset + length - 1))

    rc=0; fetch_range "$stem.grib2" "$grib" "$offset" "$last" || rc=$?
    if [[ $rc -eq 4 ]]; then
      echo "missing $run grib2 HTTP 404"; printf '%s\tgrib2_http_404\n' "$run" >> "$MISSING"; rm -f "$idx"; continue
    elif [[ $rc -ne 0 ]]; then
      echo "TRANSIENT $run grib2 fetch failed after retries"; transient=$((transient + 1)); continue
    fi
    size="$(stat -c %s "$grib")"
    if [[ "$size" != "$MSG_LEN" || "$(head -c 4 "$grib")" != "GRIB" ]]; then
      echo "INVALID $run body size=$size head=$(head -c 16 "$grib" | tr -c '[:print:]' '.')"
      rm -f "$grib"; transient=$((transient + 1)); continue
    fi
    # Full GRIB2 structural check (4.9 tpg1 0-24 h, 5.0 8 bits R=0 E=-1 D=0, 900x451, no bitmap, codes <= 200).
    python3 -I "$PARSER" check "$grib" "$ymd" "$hh" || { echo "semantic check failed for $run" >&2; rm -f "$grib"; exit 1; }
    present=$((present + 1))
    sleep "$PACE"
  done
done

if [[ $transient -gt 0 ]]; then
  echo "[$(date -Is)] $transient run(s) failed transiently; re-run download.sh to resume" >&2
  exit 1
fi
[[ $present -ge $MIN_RUNS ]] || { echo "only $present runs present (< $MIN_RUNS)" >&2; exit 1; }

# Record the realized message set with checksums (build.sh and verify.sh re-check these).
PLAN="$DL/messages.tsv"
printf 'run_id\toffset\tlength\tsha256\turl\n' > "$PLAN.tmp"
for grib in $(ls "$DL"/grib/*.grib2 | sort); do
  run="$(basename "$grib" .grib2)"
  ymd="${run%_*}"; hh="${run#*_}"; hh="${hh%z}"
  read -r offset length < <(python3 -I "$PARSER" pick-index "$DL/index/$run.index" "$ymd" "$hh")
  sha="$(sha256sum "$grib" | awk '{print $1}')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$run" "$offset" "$length" "$sha" \
    "$BASE/$ymd/${hh}z/0p4-beta/enfo/${ymd}${hh}0000-240h-enfo-ep.grib2" >> "$PLAN.tmp"
done
mv "$PLAN.tmp" "$PLAN"
missing_n=$(( $(wc -l < "$MISSING") - 1 ))
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID runs_present=$present runs_missing=$missing_n bytes_on_disk=$total_bytes"
