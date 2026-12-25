#!/usr/bin/env bash
# Documents how selection.tsv was resolved and how the pre-gate sample was
# drawn (run once at authoring time, 2026-12-25). Not part of
# download/build/verify; writes only to a scratch directory. Requests: the 2017
# TA VKI channel listing north of 54 N (~32 KB) and, for the pre-gate recorded in
# README.md, the full-2017 VKI miniSEED of 12 latitude-spread pinned stations
# (~47.6 MB).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_ta_alaska_q330_soh_system_temperature_vki_i8/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/ta_vki_mseed.py"
mkdir -p "$OUT/mseed"
curl -fsSL --max-time 120 -o "$OUT/vki2017_54n.txt" \
  "$BASE/station/1/query?net=TA&cha=VKI&minlatitude=54&level=channel&format=text&starttime=2017-01-01&endtime=2018-01-01&nodata=404"
# every station whose ONLY 2017 VKI epoch is 'Quanterra 330 Linear Phase Composite',
# 1.0 counts/celsius, 0.1 sps, empty location, spanning the whole of 2017
# (2026-12-25: 202 epochs at 195 stations -> 109 stations)
python3 -I "$TOOL" plan --vki-listing "$OUT/vki2017_54n.txt" --out "$OUT/selection.tsv"
# pre-gate: 12 pinned stations evenly spaced in latitude, full calendar 2017
python3 -I - "$OUT/selection.tsv" > "$OUT/pregate_stations.txt" <<'PY'
import sys
rows = sorted((l.split("\t") for l in open(sys.argv[1]).read().splitlines()[1:]), key=lambda r: float(r[1]))
for i in range(12):
    print(rows[round(i * (len(rows) - 1) / 11)][0])
PY
while read -r sta; do
  curl -fsSL --retry 5 --retry-delay 5 --speed-limit 1024 --speed-time 120 -o "$OUT/mseed/TA.$sta.--.VKI.2017.mseed" \
    "$BASE/dataselect/1/query?net=TA&sta=$sta&loc=--&cha=VKI&starttime=2017-01-01T00:00:00&endtime=2018-01-01T00:00:00&nodata=404"
  python3 -I "$TOOL" inspect --selection "$OUT/selection.tsv" --mseed "$OUT/mseed/TA.$sta.--.VKI.2017.mseed"
  sleep 1
done < "$OUT/pregate_stations.txt" > "$OUT/pregate_inspect.jsonl"
echo "wrote $OUT/selection.tsv and $OUT/pregate_inspect.jsonl (copy selection.tsv to $RECIPE_DIR to re-pin)"
