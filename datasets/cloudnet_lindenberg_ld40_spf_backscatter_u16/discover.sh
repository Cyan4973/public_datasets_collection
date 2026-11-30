#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time, not part
# of the download/build path).
#
# 1. Fetch the full Cloudnet raw-files listing of the LD40 instrument type
#    (GET /api/raw-files?instrument=ld40, about 18.9 MB of JSON, 17,351
#    records on 2026-11-30: two Lindenberg units, 'SPF' and 'MIR').
# 2. Keep only the DWD unit 'SPF' (instrument.uuid
#    a0dac4c9-69e7-4e3e-8387-2f4bc55330d2, pid
#    https://hdl.handle.net/21.12132/3.a0dac4c969e74e3e), filename prefix
#    SPF_, status "processed", size exactly 2,824,103 bytes (header + 360
#    one-minute profiles of 1301 gates; every line is 7,821 bytes + CRLF) and
#    the 12:00 UTC six-hour file (SPF_YYYYMMDD_1200.BSC).
# 3. For every half-month of 2006-2013 (slots starting on the 1st and the
#    15th), take the first day >= the slot start, within the same half-month,
#    that has such a file.  Half-months without any eligible file are skipped
#    and listed on stderr (the instrument archive has an outage from March to
#    July 2010).
#
#   bash discover.sh [listing.json] > sources.tsv
set -euo pipefail

WORK="$(mktemp -d /tmp/ld40_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
LISTING="${1:-}"
if [ -z "$LISTING" ]; then
  LISTING="$WORK/raw_ld40.json"
  curl --fail --silent --show-error --max-time 600 --output "$LISTING" \
    "https://cloudnet.fmi.fi/api/raw-files?instrument=ld40"
fi

python3 -I - "$LISTING" <<'PY'
import calendar, json, sys
SPF = "a0dac4c9-69e7-4e3e-8387-2f4bc55330d2"
SIZE = "2824103"
rows = json.load(open(sys.argv[1]))
idx = {}
for r in rows:
    if r["instrument"]["uuid"] != SPF or not r["filename"].startswith("SPF_"):
        continue
    if r["status"] != "processed" or r["size"] != SIZE:
        continue
    if not r["filename"].endswith("_1200.BSC"):
        continue
    if r["filename"][4:12] != r["measurementDate"].replace("-", ""):
        raise SystemExit("filename/date mismatch: " + r["filename"])
    if r["measurementDate"] in idx:
        raise SystemExit("duplicate 12:00 file for " + r["measurementDate"])
    idx[r["measurementDate"]] = r
print("slot\tdate\tuuid\tfilename\tsize\tmd5")
skipped = []
for y in range(2006, 2014):
    for m in range(1, 13):
        last = calendar.monthrange(y, m)[1]
        for a, b in ((1, 14), (15, last)):
            slot = f"{y}-{m:02d}-{a:02d}"
            for d in range(a, b + 1):
                date = f"{y}-{m:02d}-{d:02d}"
                if date in idx:
                    r = idx[date]
                    print("\t".join([slot, date, r["uuid"], r["filename"], r["size"], r["checksum"]]))
                    break
            else:
                skipped.append(slot)
print("skipped half-months: " + " ".join(skipped), file=sys.stderr)
PY
