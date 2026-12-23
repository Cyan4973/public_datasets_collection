#!/usr/bin/env python3
"""Turn a Hub'Eau referentiel/stations JSON page into the pinned stations.tsv.

Usage: discover.py <referentiel_stations.json> > stations.tsv

One row per hydrometric station (all of them, in service or closed), sorted by
code_station. Empty attributes are written as "-". download.sh queries obs_elab for these codes in batches of 100
(the API maximum for code_entite), in file order.
"""
import json
import re
import sys

COLUMNS = ["code_station", "code_site", "en_service", "type_station", "code_departement"]


def main() -> int:
    doc = json.load(open(sys.argv[1], encoding="utf-8"))
    rows = doc["data"]
    if doc.get("count") != len(rows):
        raise SystemExit(f"referentiel page incomplete: count={doc.get('count')} rows={len(rows)}")
    seen = set()
    out = []
    for row in rows:
        code = row["code_station"]
        if not re.fullmatch(r"[0-9A-Z]{10}", code or ""):
            raise SystemExit(f"unexpected code_station {code!r}")
        if code in seen:
            raise SystemExit(f"duplicate code_station {code}")
        seen.add(code)
        out.append([
            code,
            row.get("code_site") or "-",
            "true" if row.get("en_service") else "false",
            row.get("type_station") or "-",
            row.get("code_departement") or "-",
        ])
    out.sort()
    print("\t".join(COLUMNS))
    for row in out:
        print("\t".join(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
