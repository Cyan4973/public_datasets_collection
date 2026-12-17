#!/usr/bin/env python3
"""Resolve the US-federal MGD77T gravity cruises to pinned trackline URLs.

Usage: discover.py <trk_survey.h77ts> <out_sources.tsv> <out_unmapped.tsv>

Selection (from the NCEI survey table trk_survey.h77ts, 2014-10-14 edition):
  COUNTRY == "USA", COUNT_GRAV >= 1000, and INST_SHORT starting with
  "USGS", "NOAA" or "US Navy" (USGS Pacific Marine Geology / Woods Hole,
  NOAA NOS/POL/AOML/ESSA, US Navy NAVOCEANO).
Mapping: ship directory = PLATFORM lower-cased with spaces -> "_" (checked
  against the live /mgg/trk/trackline/ listing); cruise directory = the entry
  of the ship listing equal to SURVEY_ID case-folded; file =
  <cruise_dir>/mgd77/<name>.m77t where <name> is the .m77t entry of the mgd77
  listing whose stem case-folds to SURVEY_ID. Exact size and Last-Modified
  come from an HTTP HEAD. All network I/O goes through curl (subprocess).
"""
import re
import subprocess
import sys
import time

BASE = "https://www.ngdc.noaa.gov/mgg/trk/trackline/"
UA = "openzl-public-datasets-trackline-discover/1.0"
FEDERAL_PREFIXES = ("USGS", "NOAA", "US Navy")
MIN_GRAV = 1000


def curl(args):
    for attempt in range(5):
        p = subprocess.run(
            ["curl", "-sS", "--fail", "--max-time", "120", "--user-agent", UA] + args,
            capture_output=True,
        )
        if p.returncode == 0:
            return p.stdout.decode("latin-1")
        time.sleep(3 * (attempt + 1))
    return None


_listing_cache = {}


def listing(url):
    if url not in _listing_cache:
        html = curl([url])
        hrefs = [] if html is None else re.findall(r'href="([^"?/][^"]*)"', html)
        _listing_cache[url] = None if html is None else [
            h for h in hrefs if not h.startswith(("http", "mailto:", "/"))
        ]
        time.sleep(0.3)
    return _listing_cache[url]


def head(url):
    out = curl(["-I", url])
    if out is None:
        return None, None
    size = lm = None
    for line in out.splitlines():
        k, _, v = line.partition(":")
        k = k.strip().lower()
        if k == "content-length":
            size = int(v.strip())
        elif k == "last-modified":
            lm = v.strip()
    return size, lm


def select(path):
    with open(path, encoding="latin-1") as f:
        hdr = f.readline().rstrip("\r\n").split("\t")
        ix = {k: i for i, k in enumerate(hdr)}
        for line in f:
            r = line.rstrip("\r\n").split("\t")
            if len(r) != len(hdr):
                continue
            try:
                g = int(r[ix["COUNT_GRAV"]] or 0)
            except ValueError:
                continue
            if g < MIN_GRAV or r[ix["COUNTRY"]] != "USA":
                continue
            if not r[ix["INST_SHORT"]].startswith(FEDERAL_PREFIXES):
                continue
            yield {k: r[ix[k]] for k in (
                "SURVEY_ID", "PLATFORM", "INST_SRC", "INST_SHORT", "START_YR",
                "COUNT_GRAV", "GRAV_INSTR")}


def main():
    survey, out_sources, out_unmapped = sys.argv[1:4]
    root = set(h.rstrip("/") for h in (listing(BASE) or []) if h.endswith("/"))
    if len(root) < 400:
        sys.exit(f"trackline root listing too short ({len(root)})")
    rows, unmapped = [], []
    for s in select(survey):
        sid = s["SURVEY_ID"]
        ship = s["PLATFORM"].lower().replace(" ", "_")
        if ship not in root:
            unmapped.append((s, "ship_dir_missing:" + ship)); continue
        ents = listing(BASE + ship + "/")
        if ents is None:
            unmapped.append((s, "ship_listing_failed")); continue
        cdirs = [e.rstrip("/") for e in ents if e.endswith("/") and e.rstrip("/").casefold() == sid.casefold()]
        if len(cdirs) != 1:
            unmapped.append((s, f"cruise_dir_matches={len(cdirs)}")); continue
        cdir = cdirs[0]
        m = listing(BASE + ship + "/" + cdir + "/mgd77/")
        if m is None:
            unmapped.append((s, "mgd77_listing_failed")); continue
        files = [e for e in m if e.lower().endswith(".m77t") and e[:-5].casefold() == sid.casefold()]
        if len(files) != 1:
            unmapped.append((s, f"m77t_matches={len(files)}")); continue
        url = BASE + ship + "/" + cdir + "/mgd77/" + files[0]
        size, lm = head(url)
        if not size:
            unmapped.append((s, "head_failed")); continue
        rows.append((sid, ship, cdir, files[0], size, lm, s["INST_SHORT"], s["START_YR"], s["COUNT_GRAV"], url))
        print(f"ok {sid} {size}", file=sys.stderr)
    rows.sort(key=lambda r: (r[1], r[2]))
    with open(out_sources, "w") as f:
        f.write("survey_id\tship_dir\tcruise_dir\tfile\tsize_bytes\tlast_modified\tinst_short\tstart_yr\tcount_grav_table\turl\n")
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    with open(out_unmapped, "w") as f:
        f.write("survey_id\tplatform\tinst_short\treason\n")
        for s, why in unmapped:
            f.write(f"{s['SURVEY_ID']}\t{s['PLATFORM']}\t{s['INST_SHORT']}\t{why}\n")
    print(f"mapped={len(rows)} unmapped={len(unmapped)} bytes={sum(r[4] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
