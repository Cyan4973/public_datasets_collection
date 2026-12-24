#!/usr/bin/env python3
"""Pin the measure list (measures.tsv) from the EA Hydrology API listings.

Inputs (fetched with curl by discover.sh / download.sh):
  measures.json  = /hydrology/id/measures.json?observedProperty=groundwaterLevel&period=900&_limit=5000
  stations.json  = /hydrology/id/stations.json?observedProperty=groundwaterLevel&_limit=10000

Rule: every '-gw-logged-i-subdaily-mAOD-qualified' measure whose station has a
published datum >= 80.0 m (the borehole reference level above Ordnance Datum
Newlyn).  Heads in an unconfined/semi-confined borehole sit below the datum,
so datum >= 80 m is the pre-screen for stations whose heads can stay above
65.536 m; the build applies the exact all-values >= 65,536 mm rule.
Manual 'dipped' measures are never selected.

Usage: discover.py <measures.json> <stations.json> <out.tsv>
       discover.py --check <measures.json> <stations.json> <discovery_selection.tsv>   (drift report only)
"""
import json
import re
import sys

SUFFIX = "-gw-logged-i-subdaily-mAOD-qualified"
MEASURE_PREFIX = "http://environment.data.gov.uk/hydrology/id/measures/"
MIN_DATUM = 80.0
COLUMNS = ["notation", "sample_name", "station_notation", "wiski_id", "label", "datum_m", "aquifer", "date_opened", "status"]
NOTATION_RE = re.compile(r"^[0-9A-Za-z_\-]+$")


def clean(text) -> str:
    return re.sub(r"[\t\r\n]+", " ", str(text if text is not None else "")).strip()


def check_meta(doc: dict, what: str) -> None:
    meta = doc.get("meta", {})
    if meta.get("licenseName") != "OGL 3" or "open-government-licence/version/3" not in meta.get("license", ""):
        raise SystemExit(f"{what}: licence meta block missing or changed: {meta.get('license')!r} {meta.get('licenseName')!r}")


def select(measures_path: str, stations_path: str) -> list[dict]:
    measures = json.load(open(measures_path, encoding="utf-8"))
    stations = json.load(open(stations_path, encoding="utf-8"))
    check_meta(measures, measures_path)
    check_meta(stations, stations_path)
    items = measures["items"]
    if len(items) >= measures["meta"].get("limit", 5000):
        raise SystemExit("measures listing reached its _limit; raise it")
    by_station = {s["@id"]: s for s in stations["items"]}
    rows = []
    for m in items:
        notation = m["notation"]
        if not notation.endswith(SUFFIX) or m.get("period") != 900:
            continue
        if not NOTATION_RE.match(notation):
            raise SystemExit(f"unexpected characters in notation {notation!r}")
        if m["@id"] != MEASURE_PREFIX + notation:
            raise SystemExit(f"measure @id/notation mismatch: {m['@id']}")
        st = by_station.get(m["station"]["@id"])
        if st is None:
            raise SystemExit(f"station of {notation} missing from stations listing")
        datum = st.get("datum")
        if datum is None or float(datum) < MIN_DATUM:
            continue
        status = ",".join(clean(x.get("label", "")) for x in st.get("status", []) if isinstance(x, dict))
        rows.append({
            "notation": notation,
            "sample_name": notation[: -len(SUFFIX)],
            "station_notation": clean(st.get("notation")),
            "wiski_id": clean(st.get("wiskiID")),
            "label": clean(st.get("label")),
            "datum_m": repr(float(datum)),
            "aquifer": clean(st.get("aquifer")),
            "date_opened": clean(st.get("dateOpened")),
            "status": status,
        })
    rows.sort(key=lambda r: r["notation"])
    if len({r["sample_name"] for r in rows}) != len(rows):
        raise SystemExit("duplicate sample names")
    return rows


def read_tsv(path: str) -> list[dict]:
    lines = open(path, encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, line.split("\t"))) for line in lines[1:] if line]


def main() -> None:
    args = sys.argv[1:]
    if args and args[0] == "--check":
        live = select(args[1], args[2])
        pinned = read_tsv(args[3])
        live_n = {r["notation"] for r in live}
        pin_n = {r["notation"] for r in pinned}
        print(f"discover check: discovery_pin={len(pin_n)} live_selection={len(live_n)} "
              f"pinned_not_live={len(pin_n - live_n)} live_not_pinned={len(live_n - pin_n)} (drift vs the 2026-12-24 discovery is logged; the pin is used)")
        return
    rows = select(args[0], args[1])
    with open(args[2], "w", encoding="utf-8") as out:
        out.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            out.write("\t".join(r[c] for c in COLUMNS) + "\n")
    print(f"wrote {len(rows)} measures to {args[2]}")


if __name__ == "__main__":
    main()
