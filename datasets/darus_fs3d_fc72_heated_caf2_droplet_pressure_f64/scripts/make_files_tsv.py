#!/usr/bin/env python3
"""Regenerate files.tsv from a local copy of the DaRUS-5363 dataset JSON and fs3d.xmf.

Documents how the pinned resources were resolved (2026-12-29): the file ids,
sizes and MD5s come from latestVersion.files of
https://darus.uni-stuttgart.de/api/datasets/:persistentId/?persistentId=doi:10.18419/DARUS-5363
matched by filename (never hard-coded ids), and each time from the <Time> of
the fs3d.xmf grid whose pressure attribute points to that file.  Selection:
every second post-initial snapshot, pres0002, pres0004, ..., pres0050.

usage: make_files_tsv.py DATASET_JSON FS3D_XMF > files.tsv
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fs3d_build import SNAPSHOTS, xdmf_times  # noqa: E402
from pathlib import Path  # noqa: E402


def main() -> int:
    data = json.load(open(sys.argv[1], encoding="utf-8"))["data"]["latestVersion"]
    by_name = {f["dataFile"]["filename"]: f["dataFile"] for f in data["files"]}
    xt = xdmf_times(Path(sys.argv[2]))
    print("snapshot\tfile_id\tfilename\tsize_bytes\tmd5\txdmf_time_s")
    for n in SNAPSHOTS:
        name = f"pres{n:04d}.hdf"
        df = by_name[name]
        print(f"{n}\t{df['id']}\t{name}\t{df['filesize']}\t{df['md5']}\t{xt[name]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
