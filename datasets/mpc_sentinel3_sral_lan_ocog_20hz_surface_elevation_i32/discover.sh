#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (2026-12-20).
#
# For each month 2021-07 .. 2023-06 (24 months; the MPC copy of
# sentinel-3-sral-lan-l2-netcdf ends in 2023-08 and is baseline 004 from
# 2020-07 on) it runs one STAC POST /search over the UTC window
# [YYYY-MM-01, YYYY-MM-11) with the CQL2 filter
#   s3:continental_ice >= 30 AND s3:processing_timeliness = 'NT'
# and limit 100.  Each window returns ~60 items, below the 100-item page cap;
# select_granules.py refuses a page that carries a "next" link.  The
# deterministic choice (baseline 004 only, s3:sar_mode 100, duplicate
# half-orbits removed, 5 x S3A + 5 x S3B evenly spaced in start time) lives in
# scripts/select_granules.py.  Each selected standard_measurement.nc blob is
# then HEAD-checked with an anonymous SAS: Content-Length and Content-MD5 must
# equal the STAC file:size and file:checksum.  No NetCDF payload is fetched.
#
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (same columns as sources.tsv).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_sral_lan_ocog_20hz_surface_elevation_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
OUT="$LOG_DIR/discover.$RUN_TS.tsv"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
get_sas() {
  SAS_QS="$(curl -fsSL --max-time 60 "$SAS_ENDPOINT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))')"
}
get_sas

printf 'item_id\tplatform\tstart_utc\tend_utc\torbit_state\tabsolute_orbit\tcycle\trelative_orbit\tbaseline\tcontinental_ice_pct\topen_ocean_pct\turl\tsize_bytes\tmd5_hex\n' > "$OUT"
months="$(python3 -c '
for y in (2021, 2022, 2023):
    for m in range(1, 13):
        if (2021, 7) <= (y, m) <= (2023, 6):
            print(f"{y}-{m:02d}")
')"
for ym in $months; do
  body="{\"collections\":[\"sentinel-3-sral-lan-l2-netcdf\"],\"datetime\":\"${ym}-01T00:00:00Z/${ym}-11T00:00:00Z\",\"limit\":100,\"filter-lang\":\"cql2-json\",\"filter\":{\"op\":\"and\",\"args\":[{\"op\":\">=\",\"args\":[{\"property\":\"s3:continental_ice\"},30]},{\"op\":\"=\",\"args\":[{\"property\":\"s3:processing_timeliness\"},\"NT\"]}]}}"
  curl -fsS --max-time 60 --retry 5 --retry-all-errors -X POST -H 'Content-Type: application/json' -d "$body" "$STAC" -o "$WORK/search.json"
  python3 "$RECIPE_DIR/scripts/select_granules.py" "$WORK/search.json" > "$WORK/rows.tsv"
  get_sas
  while IFS=$'\t' read -r item platform start end state aorb cyc rorb bl ice ocean url size md5; do
    headers="$(curl -fsSI --max-time 60 --retry 5 --retry-all-errors "${url}?${SAS_QS}" | tr -d '\r')"
    hsize="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
    hmd5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
    hmd5_hex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$hmd5")"
    if [ "$hsize" != "$size" ] || [ "$hmd5_hex" != "$md5" ]; then
      echo "FATAL: blob headers disagree with STAC for $item: size $hsize vs $size, md5 $hmd5_hex vs $md5" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$item" "$platform" "$start" "$end" "$state" "$aorb" "$cyc" "$rorb" "$bl" "$ice" "$ocean" "$url" "$size" "$md5" >> "$OUT"
  done < "$WORK/rows.tsv"
  echo "month=$ym rows=$(wc -l < "$WORK/rows.tsv")"
done
SAS_QS=""
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$13} END {print s}' "$OUT")"
