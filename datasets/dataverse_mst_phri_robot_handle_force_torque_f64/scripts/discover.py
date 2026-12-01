#!/usr/bin/env python3
"""Regenerate sources.tsv from the Dataverse dataset JSON (documentation of how
the pins were resolved; download.sh never rewrites sources.tsv).

  curl -fsSL -o ds.json 'https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/CC355J'
  python3 -I scripts/discover.py ds.json > sources.tsv

Keeps every file of version 1.0 whose original is an xlsx trial workbook named
block_BB_case_CC.xlsx under subject_NN, except datafile 4977316
(subject_04/block_01_case_02.xlsx, 6,209 bytes), which the depositors describe
as "Corrupted file - Discard this file!!" and which Dataverse never ingested.
Sizes and MD5s are those of the original upload (originalFileSize; the
Dataverse MD5 is computed on the original bytes, verified on 4 probes).
"""
import json
import re
import sys

CORRUPT_FILE_ID = 4977316


def main() -> int:
    v = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["latestVersion"]
    rows = []
    for f in v["files"]:
        df = f["dataFile"]
        if df["id"] == CORRUPT_FILE_ID:
            continue
        name = df.get("originalFileName", df["filename"])
        m = re.fullmatch(r"block_(\d\d)_case_(\d\d)\.xlsx", name)
        if not m or not re.fullmatch(r"subject_\d\d", f.get("directoryLabel", "")):
            raise SystemExit(f"unexpected file {f.get('directoryLabel')}/{name}")
        size = df.get("originalFileSize", df["filesize"])
        rows.append((f["directoryLabel"], f"block_{m.group(1)}", f"case_{m.group(2)}", df["id"], name, size, df["md5"]))
    rows.sort()
    print("subject\tblock\tcase\tfile_id\toriginal_name\tsize\tmd5")
    for row in rows:
        print("\t".join(str(x) for x in row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
