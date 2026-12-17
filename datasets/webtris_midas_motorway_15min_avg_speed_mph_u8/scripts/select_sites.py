#!/usr/bin/env python3
"""Deterministic site selection from a WebTRIS /api/v1/sites snapshot.

Authoring-time tool: it documents how sites.tsv was produced. download.sh does
not re-run it (the live site list drifts); sites.tsv is the pinned result.

Usage: python3 -I select_sites.py <sites_snapshot.json[.gz]> <out_sites.tsv>

Rules:
  1. Status == "Active", "MIDAS site" in Description.
  2. Name matches ^M<digits>/<4-digit chainage><A|B>$: a motorway (M prefix,
     A1(M)-style names excluded) main-carriageway site. Slip-road loops
     (suffix J/K/L/M) and sub-lane variants (A1, B2 ...) are excluded because
     they are a different traffic regime.
  3. Iterate sites sorted by integer Id; greedily keep a site unless an
     already-kept site on the same motorway lies within 5.0 km of chainage on
     the same carriageway, or within 1.0 km on the opposite carriageway.
     This removes near-duplicate neighbouring loops (MIDAS sites are usually
     ~500 m apart) while still allowing both directions at one location to
     be represented when they are >= 1 km apart.
"""
import gzip
import json
import re
import sys

NAME_RE = re.compile(r"^(M\d+)/(\d{4})([AB])$")
SAME_CW_MIN = 50   # chainage units of 100 m -> 5.0 km
OPP_CW_MIN = 10    # 1.0 km


def main():
    src, out = sys.argv[1], sys.argv[2]
    raw = open(src, "rb").read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    doc = json.loads(raw)
    sites = doc["sites"]
    cand = []
    for s in sites:
        if s.get("Status") != "Active" or "MIDAS site" not in (s.get("Description") or ""):
            continue
        m = NAME_RE.match(s.get("Name") or "")
        if not m:
            continue
        cand.append((int(s["Id"]), m.group(1), int(m.group(2)), m.group(3), s))
    cand.sort(key=lambda t: t[0])
    kept = []
    for sid, mw, ch, cw, s in cand:
        clash = False
        for _, kmw, kch, kcw, _ in kept:
            if kmw != mw:
                continue
            lim = SAME_CW_MIN if kcw == cw else OPP_CW_MIN
            if abs(kch - ch) < lim:
                clash = True
                break
        if not clash:
            kept.append((sid, mw, ch, cw, s))
    with open(out, "w") as f:
        f.write("site_id\tsite_name\tmotorway\tchainage_100m\tcarriageway\tdirection\tlongitude\tlatitude\n")
        for sid, mw, ch, cw, s in kept:
            direction = s["Description"].split(";")[-1].strip()
            f.write(f"{sid}\t{s['Name']}\t{mw}\t{ch}\t{cw}\t{direction}\t{s['Longitude']:.6f}\t{s['Latitude']:.6f}\n")
    print(f"snapshot_sites={len(sites)} candidates={len(cand)} kept={len(kept)}", file=sys.stderr)


if __name__ == "__main__":
    main()
