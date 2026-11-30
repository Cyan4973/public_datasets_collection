#!/usr/bin/env bash
# Metadata-only discovery that produced sources.tsv (not run by the driver).
#
# 1. Fetch index/index.tab, the volume MD5 manifest messgrs_1001_200430.md5 and
#    the 2011 March..September directory listings (file sizes).
# 2. For every day in the catalog's documented Ge operational periods minus the
#    catalog's SPE days (scripts/grs.py GE_PERIODS / SPE_DAYS), fetch only the
#    24-byte header of every 32792-byte row with HTTP multi-range requests
#    (<= 250 ranges per request, HTTP/1.1) and decode them.
# 3. Pin, per day that holds at least one qualifying row (ACCUM_TIME == 3600,
#    START_BIN == 0, NUMBER_OF_BINS == 1024, MISSING_DATA_PACKETS == 0,
#    BAD_DATA_FLAG == 0), URL, byte size and manifest MD5 of the .dat and .lbl
#    plus the row count and qualifying-row count.
# Transfer: ~5 MB of metadata plus ~6 MB of multipart row headers.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
[[ "$DATA_DIR" = /* ]] || DATA_DIR="$REPO_ROOT/$DATA_DIR"
CANDIDATE_ID="nasa_pds_messenger_grs_hpge_gamma_spectra_u16"
WORK="$DATA_DIR/discover/$CANDIDATE_ID"
LOG_DIR="$DATA_DIR/logs/$CANDIDATE_ID"
VOL="https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-grs-rawdata-v1"
mkdir -p "$WORK/hdr" "$LOG_DIR"
exec > >(tee "$LOG_DIR/discover.latest.log") 2>&1

c() { curl -fsS --http1.1 --retry 5 --retry-delay 5 --max-time 300 "$@"; }

c -o "$WORK/index.tab" "$VOL/messgrs_1001/index/index.tab"
c -o "$WORK/messgrs_1001_200430.md5" "$VOL/messgrs_1001_200430.md5"
listings=()
for m in march april may june july august september; do
  c -o "$WORK/list_$m.html" "$VOL/messgrs_1001/data/2011/$m/"
  listings+=(--listing "$WORK/list_$m.html")
done

# Job list: doy, dat URL, row count (from listing size).
python3 -I - "$RECIPE_DIR/scripts" "$WORK" > "$WORK/header_jobs.tsv" <<'PY'
import glob, re, sys
sys.path.insert(0, sys.argv[1])
import grs
sizes = {}
for p in glob.glob(sys.argv[2] + "/list_*.html"):
    for s, href in re.findall(r"\s(\d+) <A HREF=\"([^\"]+)\"", open(p, encoding="latin-1").read()):
        sizes[href.lower()] = (int(s), href)
for doy in grs.selected_days():
    stem = "grs_raw2011%03dzzz.dat" % doy
    hit = [v for k, v in sizes.items() if k.endswith("/" + stem)]
    if len(hit) != 1:
        raise SystemExit(f"{stem}: not found once in listings")
    size, href = hit[0]
    print(f"{doy}\thttps://pds-geosciences.wustl.edu{href}\t{size // grs.ROW_BYTES}")
PY

rm -f "$WORK/headers.json"
while IFS=$'\t' read -r doy url nrows; do
  for ((a = 0; a < nrows; a += 250)); do
    b=$(( a + 250 < nrows ? a + 250 : nrows ))
    rng="$(python3 -I -c "import sys; a,b=int(sys.argv[1]),int(sys.argv[2]); print(','.join(f'{i*32792}-{i*32792+23}' for i in range(a,b)))" "$a" "$b")"
    if (( b - a == 1 )); then rng="$rng,0-23"; fi   # force a multipart answer
    c -D "$WORK/hdr/resp.h" -o "$WORK/hdr/resp.mp" -r "$rng" "$url"
    python3 -I "$RECIPE_DIR/scripts/grs.py" headers --response "$WORK/hdr/resp.mp" \
      --response-headers "$WORK/hdr/resp.h" --json "$WORK/headers.json" --key "$doy"
  done
  echo "headers doy=$doy rows=$nrows"
done < "$WORK/header_jobs.tsv"

python3 -I "$RECIPE_DIR/scripts/grs.py" plan --index "$WORK/index.tab" \
  --md5 "$WORK/messgrs_1001_200430.md5" --headers "$WORK/headers.json" \
  "${listings[@]}" --out "$WORK/sources.tsv"
echo "wrote $WORK/sources.tsv; copy it to $RECIPE_DIR/sources.tsv and update pinned totals"
