#!/usr/bin/env python3
"""Selection rule for files.tsv (run by discover.sh; not part of download/build/verify).

Input (scratch dir): ps_list.txt lines "<range>__<sol_dir> <file> <listed_size>"
taken from the Apache listings, and labels/<file>.xml (PDS4 labels of every
ESD_PS product).

Rule, fixed before looking at any pressure values:
  1. one ESD_PS CSV per sol; if a sol lists several J<nn> versions keep the
     highest <nn> (the listings of 2026-12-23 hold exactly one per sol);
  2. the label must declare the standard 13-field PS schema, a 174-byte
     header, and PS_P_CHANNEL_CH6 described as 'RSP2M type Barocap';
  3. Table_Delimited records >= 1000 (drops sols 2, 4 and 14, which hold
     232-600 rows);
  4. sort eligible products by sol and keep every STRIDE-th one starting at
     the first (positions 0, 6, 12, ...).
"""
import os
import re
import sys
import xml.etree.ElementTree as ET

NS = {"p": "http://pds.nasa.gov/pds4/pds/v1"}
M20 = "{http://pds.nasa.gov/pds4/mission/mars2020/v1}"
FIELDS = (
    "SCLK", "LMST", "LTST",
    "PS_P_CHANNEL_CH1", "PS_P_CHANNEL_CH2", "PS_P_CHANNEL_CH3", "PS_P_CHANNEL_CH4",
    "PS_P_CHANNEL_CH5", "PS_P_CHANNEL_CH6", "PS_P_CHANNEL_CH7", "PS_P_CHANNEL_CH8",
    "PS_PCONF_1", "PS_PCONF_2",
)
STRIDE = 6
MIN_RECORDS = 1000
NAME_RE = re.compile(r"^WE__(\d{4})___________ESD_PS__________________J(\d{2})\.CSV$")


def main() -> None:
    scratch = sys.argv[1]
    by_sol = {}
    for line in open(os.path.join(scratch, "ps_list.txt")):
        loc, name, _listed = line.split()
        m = NAME_RE.match(name)
        if not m:
            raise SystemExit(f"unexpected file name {name}")
        sol, ver = int(m.group(1)), int(m.group(2))
        range_dir, sol_dir = loc.split("__")
        if sol_dir != f"sol_{sol:04d}":
            raise SystemExit(f"sol mismatch {loc} {name}")
        if sol not in by_sol or ver > by_sol[sol][3]:
            by_sol[sol] = (range_dir, sol_dir, name, ver)
    eligible = []
    rejected = []
    for sol in sorted(by_sol):
        range_dir, sol_dir, name, ver = by_sol[sol]
        root = ET.parse(os.path.join(scratch, "labels", name[:-4] + ".xml")).getroot()
        fe = root.find(".//p:File", NS)
        if fe.find("p:file_name", NS).text != name:
            raise SystemExit(f"label file_name mismatch for {name}")
        size = int(fe.find("p:file_size", NS).text)
        md5 = fe.find("p:md5_checksum", NS).text.strip().lower()
        tab = root.find(".//p:Table_Delimited", NS)
        records = int(tab.find("p:records", NS).text)
        offset = int(tab.find("p:offset", NS).text)
        flds = [
            (e.find("p:name", NS).text.strip(), " ".join(e.find("p:description", NS).text.split()))
            for e in tab.iter("{%s}Field_Delimited" % NS["p"])
        ]
        lsol = int(root.find(f".//{M20}start_sol_number").text)
        vid = root.find(".//p:Identification_Area/p:version_id", NS).text.strip()
        why = None
        if tuple(n for n, _ in flds) != FIELDS:
            why = "schema"
        elif dict(flds)["PS_P_CHANNEL_CH6"] != "RSP2M type Barocap":
            why = "ch6_description"
        elif offset != 174:
            why = "header_bytes"
        elif lsol != sol:
            why = "label_sol"
        elif records < MIN_RECORDS:
            why = f"records={records}"
        if why:
            rejected.append((sol, name, why))
            continue
        eligible.append((range_dir, sol_dir, name, sol, size, md5, records, vid))
    chosen = eligible[::STRIDE]
    out = os.path.join(scratch, "files.tsv")
    with open(out, "w") as fh:
        fh.write("range_dir\tsol_dir\tfile\tsol\tsize_bytes\tmd5\trecords\tversion_id\n")
        for row in chosen:
            fh.write("\t".join(map(str, row)) + "\n")
    print(f"sols_with_ps={len(by_sol)} eligible={len(eligible)} rejected={rejected}")
    print(f"chosen={len(chosen)} bytes={sum(r[4] for r in chosen)} records={sum(r[6] for r in chosen)}")
    print(f"sol range {chosen[0][3]}-{chosen[-1][3]} -> {out}")


if __name__ == "__main__":
    main()
