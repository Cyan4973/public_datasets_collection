#!/usr/bin/env bash
# Documents how selection.tsv was resolved (run once at authoring time,
# 2026-12-20). Not part of download/build/verify; writes only to a scratch
# directory. Requests: the 2013 TA BHZ (empty location) and VM1 channel
# listings (~123 KB + ~101 KB) and, for the quality calibration recorded in
# README.md, one dataselect POST of six one-day windows (the 15th of Jan, Mar,
# May, Jul, Sep, Nov 2013) for all 109 candidate stations (~7.5 MB of miniSEED).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_ta_q330_sts2_mass_position_vm1_i8/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/ta_vm1_mseed.py"
mkdir -p "$OUT"
curl -fsSL --max-time 120 -o "$OUT/bhz2013.txt" \
  "$BASE/station/1/query?net=TA&cha=BHZ&loc=--&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404"
curl -fsSL --max-time 120 -o "$OUT/vm12013.txt" \
  "$BASE/station/1/query?net=TA&cha=VM1&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404"
# all stations whose only 2013 BHZ epoch is 'Streckeisen STS-2 G3/Quanterra 330 Linear Phase Co'
# spanning the year AND whose only 2013 VM1 epoch is 'Quanterra 330 Linear Phase Composite'
# (10.0 counts/V, V, 0.1 sps, empty location) spanning the year
python3 -I "$TOOL" plan --bhz-listing "$OUT/bhz2013.txt" --vm1-listing "$OUT/vm12013.txt" --out "$OUT/selection.tsv"
# probe: six one-day windows per candidate, per-station value statistics
python3 -I - "$OUT/selection.tsv" "$OUT/probe_post.txt" <<'PY'
import sys
stations = [l.split("\t")[0] for l in open(sys.argv[1]) if l.strip()][1:]
with open(sys.argv[2], "w") as o:
    for s in stations:
        for m in ("01", "03", "05", "07", "09", "11"):
            o.write(f"TA {s} -- VM1 2013-{m}-15T00:00:00 2013-{m}-16T00:00:00\n")
PY
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 900 \
  --data-binary @"$OUT/probe_post.txt" -o "$OUT/probe.mseed" "$BASE/dataselect/1/query"
python3 -I "$TOOL" probe-stats --probe "$OUT/probe.mseed" > "$OUT/probe_stats.txt"
echo "wrote $OUT/selection.tsv and $OUT/probe_stats.txt (copy selection.tsv to $RECIPE_DIR to re-pin)"
