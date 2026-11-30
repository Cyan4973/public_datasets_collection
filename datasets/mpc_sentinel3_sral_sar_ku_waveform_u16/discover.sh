#!/usr/bin/env bash
# Metadata-only discovery that produced the pins in download.sh (2026-11-30).
# For the 15th of each month 2026-01 and 2026-03 .. 2026-09 it runs one STAC
# search on the Planetary Computer collection sentinel-3-sral-wat-l2-netcdf,
# applies the deterministic selection in scripts/select_passes.py (3 passes
# per day, alternating 2A+1B / 1A+2B, NT timeliness, 100% SAR mode,
# s3:open_ocean >= 90, processing baseline G62), then HEADs each selected
# enhanced-measurement blob with an anonymous SAS to confirm Content-Length
# and Content-MD5 agree with the STAC file:size / file:checksum.
# No NetCDF payload is downloaded.
# Output: $DATA_DIR/logs/<id>/discover.<ts>.tsv (compare with download.sh plan).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mpc_sentinel3_sral_sar_ku_waveform_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
OUT="$LOG_DIR/discover.$RUN_TS.tsv"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

STAC="https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_ENDPOINT="https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel3euwest/sentinel-3"
SAS_QS="$(curl -fsSL --max-time 60 "$SAS_ENDPOINT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"].lstrip("?"))')"

printf 'item_id\tplatform\tstart_utc\tend_utc\torbit_state\tabsolute_orbit\trelative_orbit\topen_ocean_pct\turl\tsize_bytes\tmd5_hex\n' > "$OUT"
i=0
for day in 2026-01-15 2026-03-15 2026-04-15 2026-05-15 2026-06-15 2026-07-15 2026-08-15 2026-09-15; do
  next="$(date -u -d "$day + 1 day" +%F)"
  body="{\"collections\":[\"sentinel-3-sral-wat-l2-netcdf\"],\"datetime\":\"${day}T00:00:00Z/${next}T00:00:00Z\",\"limit\":500}"
  curl -fsS --max-time 60 -X POST -H 'Content-Type: application/json' -d "$body" "$STAC" -o "$WORK/search.json"
  python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
if any(l.get("rel") == "next" for l in d.get("links", [])):
    raise SystemExit("STAC search paginated; raise limit")
' "$WORK/search.json"
  python3 "$RECIPE_DIR/scripts/select_passes.py" "$i" "$WORK/search.json" > "$WORK/rows.tsv"
  while IFS=$'\t' read -r item platform start end state aorb rorb ocean url size md5; do
    headers="$(curl -fsSI --max-time 60 "${url}?${SAS_QS}" | tr -d '\r')"
    hsize="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-length:" {print $2}' | tail -1)"
    hmd5="$(printf '%s\n' "$headers" | awk 'tolower($1)=="content-md5:" {print $2}' | tail -1)"
    hmd5_hex="$(python3 -c 'import base64,sys; print(base64.b64decode(sys.argv[1]).hex())' "$hmd5")"
    if [ "$hsize" != "$size" ] || [ "$hmd5_hex" != "$md5" ]; then
      echo "FATAL: blob headers disagree with STAC for $item: size $hsize vs $size, md5 $hmd5_hex vs $md5" >&2
      exit 1
    fi
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$item" "$platform" "$start" "$end" "$state" "$aorb" "$rorb" "$ocean" "$url" "$size" "$md5" | tee -a "$OUT"
  done < "$WORK/rows.tsv"
  i=$((i + 1))
done
SAS_QS=""
echo "wrote $OUT rows=$(($(wc -l < "$OUT") - 1)) bytes=$(awk -F'\t' 'NR>1 {s+=$10} END {print s}' "$OUT")"
