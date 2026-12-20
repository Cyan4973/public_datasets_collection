#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time; not part
# of the download/build path).
#
# 1. Fetch the full Cloudnet raw-files listing of the FD12 instrument type
#    (GET /api/raw-files?instrument=fd12, about 4.0 MB of JSON; 3,926 records
#    on 2026-12-20, all from the single instrument 'DWD FD12P',
#    uuid fcb1c89a-b443-4692-a1c9-7e17c168629d, site lindenberg).
# 2. Keep every PWyymmdd.DAT record of that instrument whose filename matches
#    its measurementDate and whose size is >= 60,000 bytes.  A data line is at
#    least ~75 bytes, so smaller files cannot hold the 1,000 valid one-minute
#    values that build.sh requires per day; 22 files (partial days and one
#    corrupted 1,142-byte file, PW060819.DAT) are skipped here.
#    No status filter: the 8 records still flagged 'uploaded' are fetched and
#    left to the build's per-day rules (e.g. the June 2010 all-'/////' days).
# 3. Sort by date.
#
#   bash discover.sh [listing.json] > sources.tsv
set -euo pipefail

WORK="$(mktemp -d /tmp/fd12_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
LISTING="${1:-}"
if [ -z "$LISTING" ]; then
  LISTING="$WORK/raw_fd12.json"
  curl --fail --silent --show-error --max-time 600 --output "$LISTING" \
    "https://cloudnet.fmi.fi/api/raw-files?instrument=fd12"
fi

python3 -I - "$LISTING" <<'PY'
import json, re, sys
INSTR = "fcb1c89a-b443-4692-a1c9-7e17c168629d"
MIN_SIZE = 60000
rows = json.load(open(sys.argv[1]))
out, skipped, seen = [], [], set()
for r in rows:
    if r["instrument"]["uuid"] != INSTR or r["site"]["id"] != "lindenberg":
        raise SystemExit("unexpected instrument/site: " + r["filename"])
    m = re.fullmatch(r"PW(\d\d)(\d\d)(\d\d)\.DAT", r["filename"])
    d = r["measurementDate"]
    if not m or d[2:4] + d[5:7] + d[8:10] != "".join(m.groups()):
        raise SystemExit("filename/date mismatch: " + r["filename"])
    if d in seen:
        raise SystemExit("duplicate date " + d)
    seen.add(d)
    if int(r["size"]) < MIN_SIZE:
        skipped.append(r["filename"])
        continue
    out.append((d, r["uuid"], r["filename"], r["size"], r["checksum"]))
out.sort()
print("date\tuuid\tfilename\tsize\tmd5")
for row in out:
    print("\t".join(row))
print(f"kept {len(out)} files, {sum(int(r[3]) for r in out)} bytes; "
      f"skipped {len(skipped)} small files: {' '.join(sorted(skipped))}", file=sys.stderr)
PY
