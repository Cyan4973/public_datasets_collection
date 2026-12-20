#!/usr/bin/env bash
# Regenerates sources.tsv from the four NCEI DSI 6401 2024 directory listings
# (January, April, July, October). Metadata only (HTML listings, ~150 KB
# each); never downloads data files. The committed sources.tsv is what
# download.sh uses; rerun this only to re-pin after NCEI republishes files.
#
# Station rule (deterministic, content-blind): a station is eligible when its
# identifier is a 4-character ICAO id and all four months are listed with a
# file of at least MIN_BYTES (~6,400 five-minute records, i.e. a mostly
# complete month). Eligible ids are sorted and N_STATIONS are taken at evenly
# spaced positions floor(i * n_eligible / N_STATIONS).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE="https://www.ncei.noaa.gov/data/automated-surface-observing-system-five-minute/access/2024"
MONTHS="01 04 07 10"
MIN_BYTES=900000
N_STATIONS=250
TMP="$(mktemp -d /tmp/asos5_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

for m in $MONTHS; do
  curl -fsS --retry 5 --retry-delay 3 --max-time 180 -o "$TMP/list_$m.html" "$BASE/$m/"
done

python3 -I - "$TMP" "$BASE" "$RECIPE_DIR/sources.tsv" "$MIN_BYTES" "$N_STATIONS" $MONTHS <<'PY'
import re
import sys
from pathlib import Path

tmp, base, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
min_bytes, n_stations = int(sys.argv[4]), int(sys.argv[5])
months = [int(m) for m in sys.argv[6:]]
row_re = re.compile(
    r'<a href="(asos-5min-([A-Z0-9]{3,4})-2024(\d\d)\.dat)">[^<]*</a></td>\s*'
    r'<td[^>]*>([^<]*)</td>\s*<td[^>]*>(\d+)</td>'
)
found = {}
for month in months:
    text = (tmp / f"list_{month:02d}.html").read_text(encoding="utf-8")
    rows = row_re.findall(text)
    if len(rows) < 500:
        raise SystemExit(f"listing {month:02d} has only {len(rows)} rows")
    for name, station, mm, modified, size in rows:
        if int(mm) != month:
            raise SystemExit(f"listing month mismatch for {name}")
        found[(station, month)] = (name, int(size), modified.strip().replace(" ", "T"))
stations = sorted({s for s, _ in found})
eligible = [
    s for s in stations
    if len(s) == 4 and all(found.get((s, m), ("", 0, ""))[1] >= min_bytes for m in months)
]
if len(eligible) < n_stations:
    raise SystemExit(f"only {len(eligible)} eligible stations")
picked = [eligible[(i * len(eligible)) // n_stations] for i in range(n_stations)]
assert len(set(picked)) == n_stations
lines = ["station\tmonth\tfilename\tsize_bytes\tlast_modified\turl"]
for station in picked:
    for month in months:
        name, size, modified = found[(station, month)]
        lines.append(f"{station}\t2024-{month:02d}\t{name}\t{size}\t{modified}\t{base}/{month:02d}/{name}")
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
total = sum(int(line.split("\t")[3]) for line in lines[1:])
print(f"listed_stations={len(stations)} eligible={len(eligible)} picked={len(picked)} "
      f"station_months={len(lines) - 1} total_bytes={total}")
PY
