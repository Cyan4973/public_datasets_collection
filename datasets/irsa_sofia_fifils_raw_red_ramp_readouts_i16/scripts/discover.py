#!/usr/bin/env python3
"""Documentation of how files.tsv was resolved (run 2026-12-22; not part of download/build).

Network I/O is done with curl (subprocess); the script only parses what curl returns.

1. crawl:   walk the anonymous IRSA Apache listings
            https://irsa.ipac.caltech.edu/data/SOFIA/FIFI-LS/<OCxx>/<date_Fnnn>/raw/<rN>/data/si/<FolderN>/<data|Data>/
            for every observing cycle directory OC* (the top-level L4/ directory holds
            Level-4 cubes and is skipped; proc/ subtrees are skipped). The tree is bounded:
            at most 8 directory levels below a flight, one listing per directory.
            Result on 2026-12-22: 19 cycles, 128 flights, 178,774 raw FITS files,
            91,654 of them red-channel *_lw.fits.
2. headers: range-GET bytes 0-31679 of a sample of _lw files (the primary header plus the
            BINTABLE header end within ~24 kB) and parse the keywords:
              - 6 evenly spaced _lw files per flight in all 128 flights (756 files), then
              - 30 evenly spaced _lw files per flight in the 90 flights of OC5B..OC9T
                (2,514 more files).
            Every one of the 3,270 headers had RAMPLN_R = 32, C_SCHEME = 2POINT,
            C_CHOPLN = 64, DETCHAN = RED, TFORM2 = 468I, TDIM2 = (26,18) and no TZERO2.
            Cycles OC2C..OC4F (2014-2016; 216 sampled files) label the instrument mode
            INSTMODE = '2POINT' instead of SYMMETRIC_CHOP; they are excluded so that the
            whole set carries one INSTMODE value.
3. select:  among the 3,054 sampled headers of OC5B..OC9T keep OBSTYPE = OBJECT,
            INSTMODE = SYMMETRIC_CHOP, RAMPLN_R = 32, C_SCHEME = 2POINT and NAXIS2 = 7680
            (the dominant record length: 240 ramps of 32 readouts). Rejected:
              OBSTYPE = SKY 252, INSTMODE BRIGHT_OBJECT 66, TOTAL_POWER 133, OTF_TP 144,
              ASYMMETRIC_CHOP 26, SPECTRAL_SCAN 3, NAXIS2 != 7680 455 (1,024/1,280/...-row
              files). Kept: 1,975 candidates in all 90 flights (CAP_R = 1330 pF and
              ZBIAS_R = 60 mV in every one). Take ONE file per flight: the median candidate
              in URL order. -> 90 files, 14 cycles, 2017-02 .. 2022-09.
            Exact sizes from HTTP HEAD Content-Length (7,332,480 or 7,335,360 bytes).

usage: discover.py crawl > all_fits.tsv            (url <TAB> listed size)
       discover.py headers urls.txt > headers.jsonl
       discover.py select headers.jsonl > selected.jsonl
"""
import collections
import concurrent.futures as cf
import json
import re
import subprocess
import sys

BASE = "https://irsa.ipac.caltech.edu/data/SOFIA/FIFI-LS/"
ROW = re.compile(r'href="([^"?/][^"]*)".*?(\d{4}-\d\d-\d\d \d\d:\d\d)\s+([0-9.]+[KMG]?|-)')
OLD_CYCLES = {"OC2C", "OC3B", "OC3K", "OC4B", "OC4F"}
KEYS = ["OBSTYPE", "INSTMODE", "C_SCHEME", "RAMPLN_R", "C_CHOPLN", "DETCHAN", "OBJECT",
        "DATE-OBS", "CAP_R", "ZBIAS_R", "DICHROIC"]


def curl(args):
    for _ in range(4):
        r = subprocess.run(["curl", "-sf", "--max-time", "120"] + args, capture_output=True)
        if r.returncode == 0:
            return r.stdout
    raise SystemExit("curl failed: %s" % args)


def listing(url):
    text = curl([url]).decode("utf-8", "replace")
    return [(m.group(1), m.group(3)) for m in map(ROW.search, text.splitlines()) if m]


def walk(url, depth=0):
    out = []
    for name, size in listing(url):
        if name.endswith("/") and name != "proc/" and depth < 8:
            out += walk(url + name, depth + 1)
        elif name.endswith(".fits"):
            out.append((url + name, size))
    return out


def parse_headers(d):
    i, hd, out = 0, 0, {}
    while i + 80 <= len(d):
        c = d[i:i + 80].decode("ascii", "replace")
        i += 80
        if c[8:10] == "= ":
            k = c[:8].strip()
            v = c[10:].split("/")[0].strip().strip("'").strip()
            if hd == 0 and k in KEYS:
                out[k] = v
            if hd == 1 and k in ("NAXIS1", "NAXIS2", "TFORM2", "TDIM2", "TZERO2", "EXTNAME"):
                out["T_" + k] = v
        if c.startswith("END "):
            hd += 1
            i = (i + 2879) // 2880 * 2880
            if hd == 2:
                return out
    out["_truncated"] = True
    return out


def header_of(url):
    o = parse_headers(curl(["-r", "0-31679", url]))
    o["url"] = url
    return o


def main(argv):
    if argv[1:2] == ["crawl"]:
        flights = []
        for cyc, _ in listing(BASE):
            if cyc.startswith("OC"):
                flights += [BASE + cyc + f for f, _ in listing(BASE + cyc) if f.endswith("/")]
        with cf.ThreadPoolExecutor(8) as ex:
            for res in ex.map(walk, flights):
                for u, s in res:
                    print("%s\t%s" % (u, s))
    elif argv[1:2] == ["headers"] and len(argv) == 3:
        urls = [l.split("\t")[0].strip() for l in open(argv[2]) if l.strip()]
        with cf.ThreadPoolExecutor(8) as ex:
            for o in ex.map(header_of, urls):
                print(json.dumps(o), flush=True)
    elif argv[1:2] == ["select"] and len(argv) == 3:
        by_flight = collections.defaultdict(list)
        rejected = collections.Counter()
        for line in open(argv[2]):
            o = json.loads(line)
            cyc = o["url"].split("/")[6]
            if cyc in OLD_CYCLES:
                rejected["old_cycle_instmode_label"] += 1
            elif o.get("OBSTYPE") != "OBJECT":
                rejected["obstype_%s" % o.get("OBSTYPE")] += 1
            elif o.get("INSTMODE") != "SYMMETRIC_CHOP":
                rejected["instmode_%s" % o.get("INSTMODE")] += 1
            elif o.get("RAMPLN_R") != "32" or o.get("C_SCHEME") != "2POINT":
                rejected["ramp_or_chop_scheme"] += 1
            elif o.get("T_NAXIS2") != "7680":
                rejected["naxis2_not_7680"] += 1
            else:
                by_flight[o["url"].split("/")[7]].append(o)
        sys.stderr.write("rejected %s; flights %d\n" % (dict(rejected), len(by_flight)))
        for f in sorted(by_flight):
            cands = sorted(by_flight[f], key=lambda o: o["url"])
            print(json.dumps(cands[len(cands) // 2]))
    else:
        sys.stderr.write(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
