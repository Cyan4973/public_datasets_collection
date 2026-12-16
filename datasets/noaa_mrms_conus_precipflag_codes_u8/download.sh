#!/usr/bin/env bash
# Fetch the 40 pinned NOAA MRMS CONUS PrecipFlag_00.00 GRIB2 objects (2024, eight rotating
# synoptic hours) listed in scripts/plan.tsv from the public AWS Open Data bucket
# s3://noaa-mrms-pds. Each object is checked for exact size and MD5 (= the S3 ETag recorded
# at pin time), gunzip-verified, and fully decoded with the pinned GRIB2 layout asserted
# (template 5.41, 8 bits, R=-3, E=0, D=0, bitmap 255, 7000x3500 grid, PrecipFlag 209/6/0).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="noaa_mrms_conus_precipflag_codes_u8"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
PLAN="$RECIPE_DIR/scripts/plan.tsv"
PARSER="$RECIPE_DIR/scripts/mrms_grib2.py"
BASE="https://noaa-mrms-pds.s3.amazonaws.com"
UA="openzl-public-datasets-mrms-download/1.0"
EXPECTED_OBJECTS=40

mkdir -p "$DL/objects" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$PARSER" selftest

# Liveness: one-byte range GET of the first pinned object.
first_key="$(awk -F'\t' 'NR==2{print $2}' "$PLAN")"
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -r 0-0 -o /dev/null --user-agent "$UA" "$BASE/$first_key" \
  || { echo "bucket not reachable: $BASE/$first_key" >&2; exit 1; }

n=0
failed=0
while IFS=$'\t' read -r label key size md5; do
  [[ "$label" == "label" || -z "$label" ]] && continue
  n=$((n + 1))
  name="${key##*/}"
  out="$DL/objects/$name"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$size" && "$(md5sum "$out" | awk '{print $1}')" == "$md5" ]]; then
    echo "cache_hit $name"
  else
    if [[ -f "$out" ]]; then rm -f "$out"; fi
    ok=0
    for attempt in 1 2 3; do
      # A stale partial at or beyond the pinned size cannot be resumed (HTTP 416): restart it.
      if [[ -f "$out.part" && "$(stat -c %s "$out.part")" -ge "$size" ]]; then rm -f "$out.part"; fi
      if curl -fL -C - --retry 10 --retry-delay 5 --speed-limit 1024 --speed-time 120 \
          --user-agent "$UA" -o "$out.part" "$BASE/$key"; then
        got_size="$(stat -c %s "$out.part")"
        got_md5="$(md5sum "$out.part" | awk '{print $1}')"
        if [[ "$got_size" == "$size" && "$got_md5" == "$md5" ]]; then
          mv "$out.part" "$out"; ok=1; break
        fi
        echo "  mismatch attempt=$attempt size=$got_size/$size md5=$got_md5/$md5 head=$(head -c 16 "$out.part" | tr -c '[:print:]' '.')"
        rm -f "$out.part"
      else
        echo "  curl failed attempt=$attempt for $key (partial kept for resume)"
      fi
      sleep $((attempt * 5))
    done
    if [[ $ok -ne 1 ]]; then echo "FAILED $key"; failed=$((failed + 1)); continue; fi
  fi
  # Semantic validation: gzip integrity, then full GRIB2 + PNG decode with pinned layout.
  gzip -t "$out" || { echo "gzip test failed for $name" >&2; rm -f "$out"; exit 1; }
  if ! python3 -I "$PARSER" check "$out" "$key" > "$out.check.json"; then
    echo "semantic check failed for $name (MRMS packing regime changed?)" >&2
    rm -f "$out" "$out.check.json"; exit 1
  fi
  echo "ok $label $name $(python3 -I -c 'import json,sys;d=json.load(open(sys.argv[1]));print("codes=%s f0=%.4f f3=%.4f undocumented=%s" % (d["code_counts"],d["frac_code_0_no_coverage"],d["frac_code_3_no_precip"],d["undocumented_codes"]))' "$out.check.json")"
done < "$PLAN"

if [[ $failed -gt 0 ]]; then
  echo "[$(date -Is)] $failed object(s) failed; re-run download.sh to resume" >&2
  exit 1
fi
[[ $n -eq $EXPECTED_OBJECTS ]] || { echo "plan has $n objects, expected $EXPECTED_OBJECTS" >&2; exit 1; }
total_bytes="$(du -sb "$DL" | awk '{print $1}')"
echo "[$(date -Is)] download done dataset=$DATASET_ID objects=$n bytes_on_disk=$total_bytes"
