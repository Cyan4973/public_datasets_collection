#!/usr/bin/env bash
# Documents how scripts/pinned_detectors.tsv was produced (2026-12-23).
# Not part of the download/build path; prints the TSV to stdout.
# Usage: bash discover.sh > /tmp/pinned_detectors.tsv
set -euo pipefail
URL="https://data.austintexas.gov/resource/i626-g7ub.json?\$select=detid,count(*)%20as%20n,sum(volume)%20as%20sv,sum(occupancy)%20as%20so,max(volume)%20as%20mv,max(occupancy)%20as%20mo&\$group=detid&\$order=detid&\$limit=1000"
curl -fsS -g --retry 3 --max-time 600 "$URL" | python3 -B -I -c '
import json, sys
rows = json.load(sys.stdin)
print("detid\trows\tsum_volume\tsum_occupancy\tmax_volume\tmax_occupancy")
for r in rows:
    f = lambda k: str(int(float(r[k])))
    print("\t".join([r["detid"], r["n"], f("sv"), f("so"), f("mv"), f("mo")]))
'
