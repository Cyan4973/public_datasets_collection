#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time; not part
# of the download/build path).
#
# 1. Fetch the Cloudnet raw-files listing of the Warsaw HALO Doppler lidar for
#    2024 (GET /api/raw-files?instrument=halo-doppler-lidar&site=warsaw
#    &dateFrom=2024-01-01&dateTo=2024-12-31; about 39.6 MB of JSON, 34,208
#    records on 2026-12-23: 17,068 VAD, 8,561 Stare, 8,362 Background and
#    217 system files, all from instrument uuid
#    c8231fca-052b-4baa-a5e1-4963fb609801, serial 0821-213).
# 2. Keep only vertical-stare files Stare_213_YYYYMMDD_HH.hpl with status
#    "processed", filename date == measurementDate (four 15 KB stub files
#    violate this), unique filename, and size >= 45,000,000 bytes (a complete
#    hour is about 48.2-50.8 MB, ~3,400 rays; 8,498 of the 8,561 Stare files
#    qualify; the few short files are partial hours down to 15 KB).
# 3. For each 2024 month and each of the days 1 and 15, take the 12 UTC
#    file; if it is not eligible, the nearest eligible hour of the same day
#    within +/-3 h in the order 11, 13, 10, 14, 9, 15; if none, the next day
#    (up to +3 days) with the same hour order.  24 slots; two substitutions:
#    2024-05-01 -> 2024-05-02 12 UTC (all 24 Stare files of 05-01 still have
#    status "uploaded"), 2024-09-15 -> 2024-09-16 12 UTC (09-15 has only the
#    00 UTC file and a partial 01 UTC file).
#
#   bash discover.sh [listing.json] > sources.tsv
set -euo pipefail

WORK="$(mktemp -d /tmp/halo_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
LISTING="${1:-}"
if [ -z "$LISTING" ]; then
  LISTING="$WORK/raw_halo_warsaw_2024.json"
  curl --fail --silent --show-error --max-time 900 --output "$LISTING" \
    "https://cloudnet.fmi.fi/api/raw-files?instrument=halo-doppler-lidar&site=warsaw&dateFrom=2024-01-01&dateTo=2024-12-31"
fi

python3 -I - "$LISTING" <<'PY'
import collections, json, re, sys
INST = "c8231fca-052b-4baa-a5e1-4963fb609801"
MIN_SIZE = 45_000_000
rows = json.load(open(sys.argv[1]))
names = collections.Counter(r["filename"] for r in rows)
idx = {}
for r in rows:
    fn = r["filename"]
    m = re.fullmatch(r"Stare_213_(\d{8})_(\d\d)\.hpl", fn)
    if not m or r["instrument"]["uuid"] != INST or r["instrument"]["serialNumber"] != "0821-213":
        continue
    if r["site"]["id"] != "warsaw" or r["status"] != "processed" or names[fn] != 1:
        continue
    if m.group(1) != r["measurementDate"].replace("-", "") or int(r["size"]) < MIN_SIZE:
        continue
    idx[(r["measurementDate"], int(m.group(2)))] = r
order = [12]
for k in range(1, 4):
    order += [h for h in (12 - k, 12 + k) if 0 <= h <= 23]
print("slot\tdate\thour\tuuid\tfilename\tsize\tmd5")
def pick(slot_date, day):
    for h in order:
        r = idx.get((day, h))
        if r:
            print("\t".join([slot_date, day, f"{h:02d}", r["uuid"], r["filename"], r["size"], r["checksum"]]))
            if (day, h) != (slot_date, 12):
                print(f"substituted {slot_date}: {day} hour {h:02d}", file=sys.stderr)
            return True
    return False
for mo in range(1, 13):
    for d in (1, 15):
        slot = f"2024-{mo:02d}-{d:02d}"
        if not any(pick(slot, f"2024-{mo:02d}-{d + k:02d}") for k in range(4)):
            raise SystemExit("no eligible Stare file for slot " + slot)
PY
