#!/usr/bin/env python3
"""Join HEAD results with ArcGIS survey years into sources.tsv (discovery only)."""
import glob
import json
import os
import sys

BASE = "https://data.ngdc.noaa.gov/platforms/ocean/nos/coast"


def main():
    work, out = sys.argv[1], sys.argv[2]
    years = {}
    for p in sorted(glob.glob(os.path.join(work, "arcgis_*.json"))):
        with open(p) as fh:
            d = json.load(fh)
        for f in d.get("features", []):
            a = f["attributes"]
            if a.get("SURVEY_ID") and a.get("SURVEY_YEAR"):
                years[a["SURVEY_ID"]] = int(a["SURVEY_YEAR"])
    rows = []
    bad = []
    stray = []
    with open(os.path.join(work, "head_status.tsv")) as fh:
        for line in fh:
            r, s, st, sz, lm = (line.rstrip("\n").split("\t") + [""] * 5)[:5]
            # Canonical directory only: the survey number must lie inside the
            # range of the listing it was found in (drops H04000, which
            # belongs to H02001-H04000, and the stray 2010 copies of H06000 /
            # H08000 listed under the following range).
            lo, hi = (int(x[1:]) for x in r.split("-"))
            if not lo <= int(s[1:]) <= hi:
                stray.append((s, r, st))
                continue
            if st == "200" and sz.isdigit():
                rows.append((s, r, int(sz), lm, years.get(s, "")))
            elif st != "404":
                bad.append((s, st))
    if bad:
        sys.exit("non-200/404 HEAD results (re-run discovery): %r" % bad[:20])
    print("skipped out-of-range listing entries: %r" % stray)
    if len({x[0] for x in rows}) != len(rows):
        sys.exit("duplicate survey ids after canonical filtering")
    rows.sort()
    with open(out, "w") as fh:
        fh.write("survey_id\trange\tsize\tlast_modified\tsurvey_year\turl\n")
        for s, r, sz, lm, y in rows:
            fh.write("%s\t%s\t%d\t%s\t%s\t%s/%s/%s/GEODAS/%s.xyz.gz\n" % (s, r, sz, lm, y, BASE, r, s, s))
    print("sources: %d files, %d bytes" % (len(rows), sum(x[2] for x in rows)))


if __name__ == "__main__":
    main()
