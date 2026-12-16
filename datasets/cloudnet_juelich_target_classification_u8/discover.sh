#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time; not part
# of the download/build path).
#
# 1. List every Cloudnet "classification" product file of Juelich (JOYCE) with
#    measurement date in 2021 (files API; 363 files, 2021-06-03 and
#    2021-06-15 have none).
# 2. List the 2021 Juelich "radar" product files to map radar-file uuid ->
#    instrument (two radars ran in parallel in 2021: METEK MIRA-35
#    pid 3.0366fa69504f4bd6 and RPG-FMCW-94 pid 3.bcb696b18d824005).
# 3. For each classification file, fetch its per-file record
#    (sourceFileIds = its categorize file) and the categorize record
#    (sourceFileIds = radar, lidar, mwr-single, disdrometer, model files).
# 4. Keep the days whose categorize file used the MIRA-35 radar; drop the
#    days processed with the RPG-FMCW-94 (2021-11-19 .. 2021-11-22) because
#    they use a different radar, range grid (1055 gates of ~6 m to 12.1 km
#    instead of 413 gates of ~36 m to 15.1 km) and processing path.  Also
#    require volatile=false, no tombstone, not legacy, and cloudnetpy 1.96.5 /
#    cloudnet-processing 2.65.8.
# 5. Drop every day from 2021-11-17 on (GRID_CHANGE_DATE).  From that date the
#    MIRA-35 range was extended: the height axis has 445 gates (254.9 m ..
#    16,228 m, sha256 428692fd...) instead of the pinned 413 (254.9 m ..
#    15,077 m, sha256 90e324a2...).  The first 413 gates are byte-identical,
#    but the grid differs, so these days are excluded to keep one height grid.
#    The API does not expose the grid; the change was found by decoding the
#    files (all files before 2021-11-17 decode to the 413-gate grid, the
#    sampled files 2021-11-17/18/23/26/30, 12-01 and 12-31 to 445 gates).
#    Result: 318 days, 2021-01-01 .. 2021-11-16.
#
#   bash discover.sh > /tmp/autocollect/cloudnet_juelich_target_classification_u8/sources.tsv
set -euo pipefail

API="https://cloudnet.fmi.fi/api"
WORK="$(mktemp -d /tmp/cloudnet_juelich_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/cls" "$WORK/cat"

get() { curl --fail --silent --show-error --max-time 120 --retry 3 --retry-delay 5 --output "$1" "$2"; }

get "$WORK/classification.json" "$API/files?product=classification&site=juelich&dateFrom=2021-01-01&dateTo=2021-12-31"
get "$WORK/radar.json" "$API/files?product=radar&site=juelich&dateFrom=2021-01-01&dateTo=2021-12-31"

python3 -I -c 'import json,sys; [print(r["uuid"]) for r in json.load(open(sys.argv[1]))]' \
  "$WORK/classification.json" > "$WORK/cls_uuids.txt"
while read -r u; do get "$WORK/cls/$u.json" "$API/files/$u"; done < "$WORK/cls_uuids.txt"
python3 -I -c '
import json, sys, glob
for fn in glob.glob(sys.argv[1] + "/*.json"):
    ids = json.load(open(fn))["sourceFileIds"]
    assert len(ids) == 1, fn
    print(ids[0])
' "$WORK/cls" > "$WORK/cat_uuids.txt"
while read -r u; do get "$WORK/cat/$u.json" "$API/files/$u"; done < "$WORK/cat_uuids.txt"

python3 -I - "$WORK" <<'PY'
import json, sys
from pathlib import Path
work = Path(sys.argv[1])
MIRA_PID = "https://hdl.handle.net/21.12132/3.0366fa69504f4bd6"
GRID_CHANGE_DATE = "2021-11-17"  # MIRA-35 grid 413 -> 445 gates from this date
radar = {r["uuid"]: r["instrument"] for r in json.load(open(work / "radar.json"))}
rows = []
for r in json.load(open(work / "classification.json")):
    rec = json.load(open(work / "cls" / f"{r['uuid']}.json"))
    cat_uuid = rec["sourceFileIds"][0]
    cat = json.load(open(work / "cat" / f"{cat_uuid}.json"))
    radars = [radar[i] for i in cat["sourceFileIds"] if i in radar]
    assert len(radars) == 1, r["measurementDate"]
    sw = {s["id"]: s["version"] for s in cat["software"]}
    if radars[0]["pid"] != MIRA_PID:
        print(f"exclude {r['measurementDate']}: radar {radars[0]['instrumentId']}", file=sys.stderr)
        continue
    if r["measurementDate"] >= GRID_CHANGE_DATE:
        print(f"exclude {r['measurementDate']}: MIRA-35 445-gate grid", file=sys.stderr)
        continue
    assert not r["volatile"] and r["tombstoneReason"] is None and not r["legacy"], r["measurementDate"]
    assert sw == {"cloudnet-processing": "2.65.8", "cloudnetpy": "1.96.5"}, (r["measurementDate"], sw)
    radar_uuid = [i for i in cat["sourceFileIds"] if i in radar][0]
    rows.append([r["measurementDate"], r["uuid"], r["filename"], str(r["size"]), r["checksum"],
                 str(r["coverage"]), cat_uuid, radar_uuid])
rows.sort()
print("date\tuuid\tfilename\tsize\tsha256\tcoverage\tcategorize_uuid\tradar_uuid")
for row in rows:
    print("\t".join(row))
print(f"kept {len(rows)} days", file=sys.stderr)
PY
