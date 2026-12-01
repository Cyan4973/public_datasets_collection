#!/usr/bin/env python3
"""Selection rule and inventory writer for the Juno MWR perijove recipe.

Not run by the pipeline; discover.sh calls it to resolve files.tsv.

  select   --inventory collection_data_raw_inventory.csv --out selected.tsv
  finalize --selected selected.tsv --labels DIR --heads DIR --out files.tsv

Selection (fixed before looking at any count values):
  1. Take every raw EDR product in the collection inventory whose LIDVID is
     mwrPPdrYYYYDDDHH0000_r36000_v02::2.0 (full-rate hours, 36,000 rows).
  2. Sort them by start hour and group them into passes: maximal runs within
     one orbit number PP where consecutive hours are at most 3 h apart.
  3. Keep passes of 5-10 files spanning at most 10 h (the nominal nine-hour
     full-rate perijove window).  This drops the orbit-1 multi-day full-rate
     campaigns (2016-218..220, 2016-251..253), the orbit-2 14-hour run
     (2016-275) and two isolated single hours (orbits 34 and 35).
  4. Take one file per kept pass: pass k (0-based, chronological) takes the
     file at hour position k mod n within its pass, so the selection steps
     through every position of the window across perijoves.
"""
import argparse
import datetime
import os
import re
import sys

LID_RE = re.compile(
    r"urn:nasa:pds:juno_mwr:data_raw:mwr(\d\d)dr(\d{4})(\d{3})(\d\d)0000_r36000_v02::2\.0\s*$")
PASS_GAP_H = 3
MIN_FILES, MAX_FILES, MAX_SPAN_H = 5, 10, 10


def select(inventory, out):
    items = []
    with open(inventory, encoding="ascii") as fh:
        for line in fh:
            m = LID_RE.search(line.strip())
            if not m:
                continue
            orbit, year, doy, hour = int(m[1]), int(m[2]), int(m[3]), int(m[4])
            t = datetime.datetime(year, 1, 1) + datetime.timedelta(days=doy - 1, hours=hour)
            name = "MWR%02dDR%04d%03d%02d0000_R36000_V02" % (orbit, year, doy, hour)
            items.append((t, orbit, name, "%04d/%04d%03d" % (year, year, doy)))
    items.sort()
    if len(items) < 600:
        sys.exit("FATAL: only %d R36000 products in inventory" % len(items))
    passes = []
    for it in items:
        if passes and passes[-1][-1][1] == it[1] and \
                (it[0] - passes[-1][-1][0]).total_seconds() <= PASS_GAP_H * 3600:
            passes[-1].append(it)
        else:
            passes.append([it])
    kept = []
    for p in passes:
        span = (p[-1][0] - p[0][0]).total_seconds() / 3600 + 1
        if MIN_FILES <= len(p) <= MAX_FILES and span <= MAX_SPAN_H:
            kept.append(p)
        else:
            print("excluded pass orbit=%d files=%d span_h=%g start=%s"
                  % (p[0][1], len(p), span, p[0][0].isoformat()))
    with open(out, "w", encoding="ascii") as fh:
        fh.write("dir\tfile\torbit\tpass_index\tpass_files\thour_position\tstart_hour\n")
        for k, p in enumerate(kept):
            pos = k % len(p)
            t, orbit, name, d = p[pos]
            fh.write("%s\t%s\t%d\t%d\t%d\t%d\t%s\n"
                     % (d, name, orbit, k, len(p), pos, t.strftime("%Y-%m-%dT%H")))
    print("r36000_products=%d passes=%d kept=%d" % (len(items), len(passes), len(kept)))


def finalize(selected, labels, heads, out):
    rows = []
    with open(selected, encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    with open(out, "w", encoding="ascii") as fo:
        fo.write("dir\tfile\torbit\tpass_index\tpass_files\thour_position\t"
                 "size_bytes\tmd5\trows\tstart_time\n")
        for r in rows:
            lbl = open(os.path.join(labels, r["file"] + ".LBL"), encoding="ascii").read()
            md5 = re.search(r'MD5_CHECKSUM\s*=\s*"([0-9a-f]{32})"', lbl)[1]
            nrows = int(re.search(r"\bROWS\s*=\s*(\d+)", lbl)[1])
            start = re.search(r"\bSTART_TIME\s*=\s*(\S+)", lbl)[1]
            prod = re.search(r'PRODUCT_ID\s*=\s*"([^"]+)"', lbl)[1]
            if prod != r["file"] + ".CSV" or nrows != 36000:
                sys.exit("FATAL: label mismatch for %s" % r["file"])
            head = open(os.path.join(heads, r["file"] + ".head"), encoding="latin-1").read()
            sizes = re.findall(r"(?im)^content-length:\s*(\d+)", head)
            if not sizes:
                sys.exit("FATAL: no Content-Length for %s" % r["file"])
            fo.write("%s\t%s.CSV\t%s\t%s\t%s\t%s\t%s\t%s\t%d\t%s\n"
                     % (r["dir"], r["file"], r["orbit"], r["pass_index"], r["pass_files"],
                        r["hour_position"], sizes[-1], md5, nrows, start))
    print("wrote %s (%d files)" % (out, len(rows)))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("select")
    a.add_argument("--inventory", required=True)
    a.add_argument("--out", required=True)
    b = sub.add_parser("finalize")
    b.add_argument("--selected", required=True)
    b.add_argument("--labels", required=True)
    b.add_argument("--heads", required=True)
    b.add_argument("--out", required=True)
    args = ap.parse_args()
    if args.cmd == "select":
        select(args.inventory, args.out)
    else:
        finalize(args.selected, args.labels, args.heads, args.out)


if __name__ == "__main__":
    main()
