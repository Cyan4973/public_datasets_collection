#!/usr/bin/env python3
"""Resolve files.tsv for the MAVEN NGIMS L1B osnb recipe (used by discover.sh).

  select_files.py picks   <scratch>   inventory CSV -> picks.tsv (selection rule)
  select_files.py finalize <scratch> <files.tsv>
                                      picks.tsv + heads/ + labels/ -> files.tsv

Selection rule (fixed before looking at any counts values):
  * population = every product of collection_ngims_l1b_inventory.csv whose LID
    is urn:nasa:pds:maven_ngims:l1b:mvn_ngi_l1b_osnb-<tid>_<yyyymmdd>t<hhmmss>
    (2,468 products, all version 9.1 as of the 2026-05-14 inventory); osion,
    ibion, obion and cal-* products are excluded;
  * sort by TID (the experiment number in the file name);
  * take K = 170 products at positions round(i * (N - 1) / (K - 1)),
    i = 0..K-1 (evenly spaced over the mission, 2014-11 .. 2025-12).
  * then drop HIGH_ALTITUDE_TIDS (15 products).  This correction was made in
    the build phase after the first download, NOT from counts values: their
    ALT_IAU never drops below ~4,280 km (min alt per file 4,278-5,822 km),
    while every other pick reaches periapsis at ~120-200 km (all < 500 km).
    They are the high-altitude background passes that make up nearly all
    osnb products after 2017-11, when NGIMS periapsis science moved to ion
    mode (osion); 3 of them fall in 2015-2017.  Result: 155 periapsis passes,
    2014-11 .. 2017-11.  build/verify fail on any file whose min ALT_IAU is
    >= 500 km.
File name = <product>_v<VV>_r<RR>.csv with T upper-cased; directory =
l1b/<yyyy>/<mm>/ from the product date (true for every listed product).
"""
import re
import sys
from pathlib import Path

K = 170
HIGH_ALTITUDE_TIDS = {16551, 17127, 22395, 27173, 29751, 33759, 36363, 39163, 42323,
                      47819, 51135, 54171, 57671, 60427, 63351}
LID_RE = re.compile(
    r"^urn:nasa:pds:maven_ngims:l1b:(mvn_ngi_l1b_osnb-(\d+)_(\d{8})t(\d{6}))::(\d+)\.(\d+)$")


def picks(scratch):
    scratch = Path(scratch)
    prods = []
    for ln in (scratch / "collection_ngims_l1b_inventory.csv").read_text().splitlines():
        parts = ln.strip().split(",")
        if len(parts) != 2 or "l1b:mvn_ngi_l1b_osnb-" not in parts[1]:
            continue
        m = LID_RE.match(parts[1])
        if not m:
            raise SystemExit(f"unparsed osnb LID {parts[1]!r}")
        _, tid, date, hms, vmaj, vmin = m.groups()
        fname = f"mvn_ngi_l1b_osnb-{tid}_{date}T{hms}_v{int(vmaj):02d}_r{int(vmin):02d}.csv"
        prods.append((int(tid), date, fname))
    prods.sort()
    n = len(prods)
    if n < 2000:
        raise SystemExit(f"only {n} osnb products in inventory")
    if len({p[0] for p in prods}) != n:
        raise SystemExit("duplicate TIDs in inventory")
    idx = sorted({round(i * (n - 1) / (K - 1)) for i in range(K)})
    if len(idx) != K:
        raise SystemExit("selection collision")
    with open(scratch / "picks.tsv", "w") as fh:
        fh.write("inv_pos\ttid\tdir\tfile\n")
        for i in idx:
            tid, date, fname = prods[i]
            fh.write(f"{i}\t{tid}\t{date[:4]}/{date[4:6]}\t{fname}\n")
    print(f"population={n} picks={len(idx)} first={prods[idx[0]][2]} last={prods[idx[-1]][2]}")


def last_content_length(head_text):
    vals = re.findall(r"(?im)^content-length:\s*(\d+)\s*$", head_text)
    codes = re.findall(r"(?m)^HTTP/\S+\s+(\d{3})", head_text)
    if not vals or not codes or codes[-1] != "200":
        return None
    return int(vals[-1])


def label_fields(xml):
    def one(pat):
        m = re.search(pat, xml, re.S)
        if not m:
            raise ValueError(pat)
        return m.group(1).strip()
    table = one(r"<Table_Delimited>(.*?)</Table_Delimited>")
    return {
        "label_file_name": one(r"<file_name>([^<]+)</file_name>"),
        "start": one(r"<start_date_time>([^<]+)</start_date_time>"),
        "stop": one(r"<stop_date_time>([^<]+)</stop_date_time>"),
        "header_bytes": int(one(r"<Header>.*?<object_length unit=\"byte\">(\d+)</object_length>")),
        "records": int(re.search(r"<records>(\d+)</records>", table).group(1)),
    }


def finalize(scratch, out):
    scratch = Path(scratch)
    rows = [ln.split("\t") for ln in (scratch / "picks.tsv").read_text().splitlines()[1:]]
    total = 0
    with open(out, "w") as fh:
        fh.write("inv_pos\ttid\tdir\tfile\tsize_bytes\trecords\theader_bytes\tstart_utc\tstop_utc\n")
        for inv_pos, tid, d, f in rows:
            if int(tid) in HIGH_ALTITUDE_TIDS:
                continue
            size = last_content_length((scratch / "heads" / (f + ".head")).read_text(errors="replace"))
            if size is None:
                raise SystemExit(f"{f}: no 200 Content-Length")
            lab = label_fields((scratch / "labels" / (f[:-4] + ".xml")).read_text())
            if lab["label_file_name"] != f:
                raise SystemExit(f"{f}: label names {lab['label_file_name']}")
            if size < 1_000_000:
                raise SystemExit(f"{f}: only {size} bytes")
            total += size
            fh.write(f"{inv_pos}\t{tid}\t{d}\t{f}\t{size}\t{lab['records']}\t{lab['header_bytes']}"
                     f"\t{lab['start']}\t{lab['stop']}\n")
    print(f"files={len(rows) - len(HIGH_ALTITUDE_TIDS)} total_bytes={total}")


if __name__ == "__main__":
    if sys.argv[1] == "picks":
        picks(sys.argv[2])
    elif sys.argv[1] == "finalize":
        finalize(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
