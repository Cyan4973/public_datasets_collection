#!/usr/bin/env python3
"""Selection rule for files.tsv (run by discover.sh; not part of download/build/verify).

Input (scratch dir): ats_list.txt lines "<range>__<sol_dir> <file> <listed_size>"
taken from the Apache listings, and labels/<file>.xml (PDS4 labels of every
ESD_ATS product).

Rule, fixed before looking at any ATS values:
  1. one ESD_ATS CSV per sol; if a sol lists several J<nn> versions keep the
     highest <nn>;
  2. the label must declare the standard 13-field ATS schema, a 126-byte
     header, ATS_ATS1 as ASCII_Integer (max length 5) described as
     'Thermocouple counts of the unit mounted on the RSM at 50 degrees', and
     the label start_sol_number must equal the folder sol;
  3. Table_Delimited records >= 1000;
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
    "ATS_ATS1", "ATS_ATS2", "ATS_ATS3", "ATS_ATS4", "ATS_ATS5",
    "ATS_ATS1_PRT", "ATS_ATS2_PRT", "ATS_ATS3_PRT", "ATS_ATS4_PRT", "ATS_ATS5_PRT",
)
ATS1_DESC = "Thermocouple counts of the unit mounted on the RSM at 50 degrees"
STRIDE = 6
MIN_RECORDS = 1000
NAME_RE = re.compile(r"^WE__(\d{4})___________ESD_ATS_________________J(\d{2})\.CSV$")


def text(e, path):
    x = e.find(path, NS)
    return " ".join(x.text.split()) if x is not None and x.text else ""


def main() -> None:
    scratch = sys.argv[1]
    by_sol = {}
    multi = 0
    for line in open(os.path.join(scratch, "ats_list.txt")):
        loc, name, _listed = line.split()
        m = NAME_RE.match(name)
        if not m:
            raise SystemExit(f"unexpected file name {name}")
        sol, ver = int(m.group(1)), int(m.group(2))
        range_dir, sol_dir = loc.split("__")
        if sol_dir != f"sol_{sol:04d}":
            raise SystemExit(f"sol mismatch {loc} {name}")
        if sol in by_sol:
            multi += 1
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
        flds = {}
        order = []
        for e in tab.iter("{%s}Field_Delimited" % NS["p"]):
            n = text(e, "p:name")
            order.append(n)
            flds[n] = (text(e, "p:data_type"), text(e, "p:maximum_field_length"), text(e, "p:description"))
        lsol = int(root.find(f".//{M20}start_sol_number").text)
        vid = root.find(".//p:Identification_Area/p:version_id", NS).text.strip()
        why = None
        if tuple(order) != FIELDS:
            why = "schema"
        elif flds["ATS_ATS1"] != ("ASCII_Integer", "5", ATS1_DESC):
            why = f"ats1_field={flds['ATS_ATS1']}"
        elif offset != 126:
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
    print(f"sols_with_ats={len(by_sol)} extra_versions={multi} eligible={len(eligible)} rejected={rejected}")
    print(f"chosen={len(chosen)} bytes={sum(r[4] for r in chosen)} records={sum(r[6] for r in chosen)}")
    print(f"sol range {chosen[0][3]}-{chosen[-1][3]} -> {out}")


if __name__ == "__main__":
    main()
