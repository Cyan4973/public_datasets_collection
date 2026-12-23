#!/usr/bin/env bash
# Documents how selection.tsv and probe_report.txt were resolved (run once at
# authoring time, 2026-12-23). Not part of download/build/verify; writes only to
# a scratch directory. Requests: the TA BDO response listing (~2.1 MB StationXML)
# and 64 small dataselect POSTs (three 2-minute windows each, ~20 KB per POST).
# A single POST with all 192 windows returned HTTP 504 (gateway timeout)
# repeatedly on 2026-12-23, so the probe is split per station-day.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_ta_setra278_bdo_barometric_pressure_counts_i32/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/ta_bdo_mseed.py"
mkdir -p "$OUT/probe"
curl -fsSL --max-time 300 -o "$OUT/ta_bdo_response.xml" \
  "$BASE/station/1/query?net=TA&cha=BDO&level=response&format=xml&nodata=404"
# 64 station-days: 14 from the stations at >= 1000 m (evenly over their assigned
# days), 50 spread over the year bins 2010-11, 2012, 2013, 2014-15, 2016, 2017,
# 2018-20 and evenly over elevation rank inside each bin; probe 02:00, 10:00 and
# 18:00 UTC for 120 s each
python3 -I "$TOOL" candidates --listing "$OUT/ta_bdo_response.xml" > "$OUT/candidates.txt"
python3 -I "$TOOL" probe-body --listing "$OUT/ta_bdo_response.xml" --out "$OUT/probe_post.txt"
: > "$OUT/probe.mseed"
awk '{print $2}' "$OUT/probe_post.txt" | uniq | while read -r sta; do
  grep " $sta EP BDO " "$OUT/probe_post.txt" > "$OUT/probe/$sta.txt"
  code="$(curl -sS --retry 5 --retry-delay 10 --retry-all-errors --max-time 300 \
    --data-binary @"$OUT/probe/$sta.txt" -o "$OUT/probe/$sta.mseed" -w '%{http_code}' "$BASE/dataselect/1/query" || true)"
  echo "$sta HTTP $code $(stat -c %s "$OUT/probe/$sta.mseed" 2>/dev/null || echo 0)"
  [[ "$code" == 200 ]] && cat "$OUT/probe/$sta.mseed" >> "$OUT/probe.mseed"
done
# keep a station-day only if all three windows hold >= 90% of their samples,
# >= 40 distinct counts, no stuck run, and only physically plausible counts
python3 -I "$TOOL" plan --listing "$OUT/ta_bdo_response.xml" --probe "$OUT/probe.mseed" \
  --out "$OUT/selection.tsv" > "$OUT/probe_report.txt"
echo "wrote $OUT/selection.tsv and $OUT/probe_report.txt (copy to $RECIPE_DIR to re-pin)"
