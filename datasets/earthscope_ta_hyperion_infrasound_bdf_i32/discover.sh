#!/usr/bin/env bash
# Documents how selection.tsv and probe_report.txt were resolved (run once at
# authoring time, 2026-11-30). Not part of download/build/verify; writes only to
# a scratch directory. Makes two small requests: the 2017 TA BDF channel
# listing (~78 KB) and one dataselect POST of 192 two-minute probe windows
# (~2.3 MB of miniSEED).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_ta_hyperion_infrasound_bdf_i32/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/ta_bdf_mseed.py"
mkdir -p "$OUT"
curl -fsSL --max-time 120 -o "$OUT/ta_bdf_2017.txt" \
  "$BASE/station/1/query?net=TA&cha=BDF&level=channel&format=text&starttime=2017-01-01&endtime=2018-01-01&nodata=404"
# 64 stations evenly spaced (code order) among the 131 with one standard
# Hyperion EP/BDF 40 sps epoch covering all of 2017, each assigned one day
# evenly spread over 2017-01-02..2017-12-29; probe 02:00, 10:00, 18:00 UTC.
python3 -I "$TOOL" probe-body --listing "$OUT/ta_bdf_2017.txt" --out "$OUT/probe_post.txt"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 600 \
  --data-binary @"$OUT/probe_post.txt" -o "$OUT/probe.mseed" "$BASE/dataselect/1/query"
# keep a station-day only if all three windows hold >= 90% of their samples,
# >= 50 distinct counts, no dominant value and no 24-bit full-scale clipping
python3 -I "$TOOL" plan --listing "$OUT/ta_bdf_2017.txt" --probe "$OUT/probe.mseed" \
  --out "$OUT/selection.tsv" > "$OUT/probe_report.txt"
echo "wrote $OUT/selection.tsv and $OUT/probe_report.txt (copy to $RECIPE_DIR to re-pin)"
