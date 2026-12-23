"""Check the data.nist.gov RMM record against sources.tsv (used by download.sh).

usage: check_record.py <rmm_record.json> <recipe_dir>
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gyro_common as gc  # noqa: E402

rec_path, recipe_dir = sys.argv[1], sys.argv[2]
doc = json.load(open(rec_path, encoding="utf-8"))
if doc.get("ResultCount") != 1:
    raise SystemExit("FATAL: RMM query returned %r records" % doc.get("ResultCount"))
rec = doc["ResultData"][0]
checks = {
    "@id": "ark:/88434/mds1081gnt",
    "ediid": gc.EDIID,
    "title": "Linear Axis Testbed - Rail Degradation Experiment 01",
    "doi": "doi:10.18434/T4/1502585",
    "license": "https://www.nist.gov/open/license",
    "accessLevel": "public",
}
for k, v in checks.items():
    if rec.get(k) != v:
        raise SystemExit("FATAL: RMM %s = %r, expected %r" % (k, rec.get(k), v))

comps = {c["filepath"]: c for c in rec.get("components", []) if "filepath" in c}
zips = sorted(k for k in comps if k.endswith(".zip"))
sources = gc.load_sources(recipe_dir)
if zips != [s["date"] + ".zip" for s in sources]:
    raise SystemExit("FATAL: RMM zip list %r differs from sources.tsv" % zips)
for s in sources:
    c = comps[s["date"] + ".zip"]
    if int(c.get("size", -1)) != s["zip_size"]:
        raise SystemExit("FATAL: %s.zip size %r != pinned %d" % (s["date"], c.get("size"), s["zip_size"]))
    h = (c.get("checksum") or {}).get("hash")
    if h != s["zip_sha256"]:
        raise SystemExit("FATAL: %s.zip sha256 %r != pinned %s" % (s["date"], h, s["zip_sha256"]))
    if c.get("downloadURL") != gc.BASE_URL + s["date"] + ".zip":
        raise SystemExit("FATAL: %s.zip downloadURL changed: %r" % (s["date"], c.get("downloadURL")))
print("record ok: @id=%s doi=%s license=%s accessLevel=public version=%s modified=%s zips=%d"
      % (rec["@id"], rec["doi"], rec["license"], rec.get("version"), rec.get("modified"), len(zips)))
