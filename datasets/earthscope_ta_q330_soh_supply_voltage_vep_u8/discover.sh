#!/usr/bin/env bash
# Documents how selection.tsv was resolved (run once at authoring time,
# 2026-12-20). Not part of download/build/verify; writes only to a scratch
# directory. Requests: the 2013 TA VEP channel listing (~103 KB) and, for the
# quality calibration recorded in README.md, one dataselect POST of two
# one-day windows (2013-04-15, 2013-10-15) for all 222 candidate stations
# (~4.4 MB of miniSEED).
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-/tmp/autocollect/earthscope_ta_q330_soh_supply_voltage_vep_u8/discover}"
BASE="https://service.earthscope.org/fdsnws"
TOOL="$RECIPE_DIR/scripts/ta_vep_mseed.py"
mkdir -p "$OUT"
curl -fsSL --max-time 120 -o "$OUT/vep2013.txt" \
  "$BASE/station/1/query?net=TA&cha=VEP&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404"
# the first 100 stations in station-code (alphabetical) order among the 222 whose only 2013 VEP
# epoch is a standard Quanterra 330 epoch (6.66667 counts/V, 0.1 sps, empty
# location) spanning the whole year
python3 -I "$TOOL" plan --listing "$OUT/vep2013.txt" --out "$OUT/selection.tsv" --count 100
# probe: two one-day windows per candidate, per-station value statistics
python3 -I - "$OUT/vep2013.txt" "$OUT/probe_post.txt" <<'PY'
import collections, sys
rows = [l.rstrip("\n").split("|") for l in open(sys.argv[1]) if not l.startswith("#")]
by = collections.defaultdict(list)
for f in rows:
    by[f[1]].append(f)
with open(sys.argv[2], "w") as o:
    for s in sorted(by):
        ep = by[s]
        if len(ep) == 1 and ep[0][15] <= "2013-01-01T00:00:00" and ep[0][16] >= "2014-01-01T00:00:00":
            for d0, d1 in (("2013-04-15T00:00:00", "2013-04-16T00:00:00"), ("2013-10-15T00:00:00", "2013-10-16T00:00:00")):
                o.write(f"TA {s} -- VEP {d0} {d1}\n")
PY
curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors --max-time 600 \
  --data-binary @"$OUT/probe_post.txt" -o "$OUT/probe.mseed" "$BASE/dataselect/1/query"
python3 -I "$TOOL" probe-stats --probe "$OUT/probe.mseed" > "$OUT/probe_stats.txt"
echo "wrote $OUT/selection.tsv and $OUT/probe_stats.txt (copy selection.tsv to $RECIPE_DIR to re-pin)"
