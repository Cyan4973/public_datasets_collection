#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time; not part
# of the download/build path).
#
# Selection: ISCCP H-series HXG v01r00, the 00:00 UTC file of the 1st day of
# every odd month (Jan, Mar, May, Jul, Sep, Nov) of 2005..2016 = 72 files.
# For each month, fetch the NCEI Apache directory listing hxg/YYYYMM/ and pin
# the exact file name (the CS/EQ suffix varies by file), the listed size in
# bytes and the listed modification time.
#
#   bash discover.sh > /tmp/autocollect/ncei_isccp_h_hxg_ir_cloud_top_pressure_codes_u8/sources.tsv
set -euo pipefail

BASE="https://www.ncei.noaa.gov/data/international-satellite-cloud-climate-project-isccp-h-series-data/access/isccp/hxg"
WORK="$(mktemp -d /tmp/isccp_hxg_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

printf 'date\tfilename\tsize\tlisted_mtime\n'
for year in $(seq 2005 2016); do
  for month in 01 03 05 07 09 11; do
    ym="$year$month"
    curl --fail --silent --show-error --max-time 120 --retry 3 --retry-delay 5 \
      --output "$WORK/$ym.html" "$BASE/$ym/"
    python3 -I - "$WORK/$ym.html" "$year" "$month" <<'PY'
import re, sys
path, year, month = sys.argv[1:4]
html = open(path, encoding="utf-8", errors="replace").read()
pat = re.compile(
    r'<a href="(ISCCP\.HXG\.v01r00\.GLOBAL\.%s\.%s\.01\.0000\.GPC\.10KM\.[A-Z0-9.]+\.nc)">[^<]*</a></td>\s*'
    r'<td align="right">([0-9-]+ [0-9:]+)\s*</td>\s*<td align="right">\s*([0-9]+)\s*</td>' % (year, month))
hits = pat.findall(html)
if len(hits) != 1:
    sys.exit(f"expected exactly one 00:00 UTC day-01 file for {year}-{month}, found {len(hits)}")
name, mtime, size = hits[0]
print(f"{year}-{month}-01\t{name}\t{size}\t{mtime}")
PY
  done
done
