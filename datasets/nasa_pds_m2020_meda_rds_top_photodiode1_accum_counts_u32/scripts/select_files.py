#!/usr/bin/env python3
"""Selection rule for files.tsv (run by discover.sh; not part of download/build/verify).

Two steps, both fixed before looking at any photodiode values:

  pick <scratch>      reads rds_list.txt ("<range>__<sol_dir> <file> <listed_size>"
                      from the Apache listings), keeps the highest J<nn>
                      ESD_RDS CSV per sol, sorts by sol and keeps positions
                      0, STRIDE, 2*STRIDE, ... ; writes picked.txt.
  finalize <scratch>  reads labels/<file>.xml of the picked products and drops
                      (never replaces) any product whose label does not
                      declare the standard 98-field RDS schema, a 1937-byte
                      header, field 22 RDS_TOP_SE_1_ACCUM described as the
                      nominal-mode Top Mount Photodiode 1 (RDS_CHANNEL_9_ACCUM),
                      the matching sol, and >= MIN_RECORDS table records;
                      writes files.tsv.

The stride exists only to keep the download near 3 GB under the 5 GB
driver cap; it is not a value-based choice.  Labels are fetched only for the
picked products (about 10 MB of XML instead of ~100 MB for all 1,860).
"""
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meda_rds import FIELDS, HEADER  # noqa: E402

NS = {"p": "http://pds.nasa.gov/pds4/pds/v1"}
M20 = "{http://pds.nasa.gov/pds4/mission/mars2020/v1}"
STRIDE = 12
MIN_RECORDS = 1000
NAME_RE = re.compile(r"^WE__(\d{4})___________ESD_RDS_________________J(\d{2})\.CSV$")
TOP1_DESC = ("Accumulated value of the Top Mount Photodiode 1 in nominal mode. "
             "Corresponds to flight software channel RDS_CHANNEL_9_ACCUM.")


def pick(scratch):
    by_sol = {}
    for line in open(os.path.join(scratch, "rds_list.txt")):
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
    sols = sorted(by_sol)
    chosen = sols[::STRIDE]
    with open(os.path.join(scratch, "picked.txt"), "w") as fh:
        for s in chosen:
            range_dir, sol_dir, name, _ = by_sol[s]
            fh.write(f"{range_dir} {sol_dir} {name}\n")
    print(f"sols_with_rds={len(sols)} picked={len(chosen)} (stride {STRIDE}) sols {chosen[0]}-{chosen[-1]}")


def finalize(scratch):
    rows, rejected = [], []
    for line in open(os.path.join(scratch, "picked.txt")):
        range_dir, sol_dir, name = line.split()
        sol = int(NAME_RE.match(name).group(1))
        root = ET.parse(os.path.join(scratch, "labels", name[:-4] + ".xml")).getroot()
        fe = root.find(".//p:File", NS)
        if fe.find("p:file_name", NS).text != name:
            raise SystemExit(f"label file_name mismatch for {name}")
        size = int(fe.find("p:file_size", NS).text)
        md5 = fe.find("p:md5_checksum", NS).text.strip().lower()
        hdr = root.find(".//p:Header", NS)
        hdr_len = int(hdr.find("p:object_length", NS).text)
        tab = root.find(".//p:Table_Delimited", NS)
        records = int(tab.find("p:records", NS).text)
        offset = int(tab.find("p:offset", NS).text)
        flds = [(e.find("p:name", NS).text.strip(), " ".join(e.find("p:description", NS).text.split()))
                for e in tab.iter("{%s}Field_Delimited" % NS["p"])]
        lsol = int(root.find(f".//{M20}start_sol_number").text)
        vid = root.find(".//p:Identification_Area/p:version_id", NS).text.strip()
        why = None
        if tuple(n for n, _ in flds) != FIELDS:
            why = "schema"
        elif dict(flds)["RDS_TOP_SE_1_ACCUM"] != TOP1_DESC:
            why = "top1_description"
        elif offset != len(HEADER) or hdr_len != len(HEADER):
            why = "header_bytes"
        elif lsol != sol:
            why = "label_sol"
        elif records < MIN_RECORDS:
            why = f"records={records}"
        if why:
            rejected.append((sol, name, why))
            continue
        rows.append((range_dir, sol_dir, name, sol, size, md5, records, vid))
    out = os.path.join(scratch, "files.tsv")
    with open(out, "w") as fh:
        fh.write("range_dir\tsol_dir\tfile\tsol\tsize_bytes\tmd5\trecords\tversion_id\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"kept={len(rows)} rejected={rejected}")
    print(f"bytes={sum(r[4] for r in rows)} records={sum(r[6] for r in rows)} "
          f"sols {rows[0][3]}-{rows[-1][3]} -> {out}")


if __name__ == "__main__":
    {"pick": pick, "finalize": finalize}[sys.argv[1]](sys.argv[2])
