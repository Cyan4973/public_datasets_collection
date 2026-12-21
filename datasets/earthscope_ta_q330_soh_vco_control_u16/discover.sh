#!/usr/bin/env bash
# Documents how selection.tsv was resolved (run once at authoring time,
# 2026-12-20). Not part of download/build/verify; writes only to a scratch
# directory. Requests: the 2013 TA VCO channel listing (~103 KB) and one
# dataselect POST of two one-day windows (2013-04-15, 2013-10-15) for all 212
# candidate stations (~3.7 MB of miniSEED).
#
# Rule: candidates are stations whose ONLY 2013 VCO epoch is exactly
# 'Quanterra 330 Linear Phase Composite' (no 330HR, no 'Below 100'), empty
# location, 0.1 sps, spanning all of 2013 (212 stations). Of those, keep the
# ones whose two probe days hold >= 17,000 of 17,280 values (176; VCO archiving
# at ~30 south-eastern stations stops around October 2013 even though the
# epoch stays open), then pin every 2nd in station-code order (88 stations).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_ta_q330_soh_vco_control_u16/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/ta_vco_mseed.py"
mkdir -p "$OUT"
curl -fsSL --max-time 120 -o "$OUT/vco2013.txt" \
  "$BASE/station/1/query?net=TA&cha=VCO&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404"
# all 212 candidates (stride 1) to build the probe request
python3 -I "$TOOL" plan --listing "$OUT/vco2013.txt" --out "$OUT/candidates.tsv" --stride 1
tail -n +2 "$OUT/candidates.tsv" | while IFS=$'\t' read -r sta _rest; do
  for win in "2013-04-15T00:00:00 2013-04-16T00:00:00" "2013-10-15T00:00:00 2013-10-16T00:00:00"; do
    echo "TA $sta -- VCO $win"
  done
done > "$OUT/probe_post.txt"
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 600 \
  --data-binary @"$OUT/probe_post.txt" -o "$OUT/probe.mseed" "$BASE/dataselect/1/query"
python3 -I "$TOOL" probe-stats --probe "$OUT/probe.mseed" > "$OUT/probe_stats.txt"
python3 -I "$TOOL" plan --listing "$OUT/vco2013.txt" --probe "$OUT/probe.mseed" --out "$OUT/selection.tsv" --stride 2
echo "wrote $OUT/selection.tsv and $OUT/probe_stats.txt (copy selection.tsv to $RECIPE_DIR to re-pin)"
