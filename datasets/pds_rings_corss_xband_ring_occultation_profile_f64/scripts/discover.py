#!/usr/bin/env python3
"""Resolve the pinned selection (sources.tsv) from locally fetched evidence.

Run once by the recipe author after fetching, with curl, the volume
index/index.tab, CORSS_8xxx/CORSS_8001_md5.txt and the 100 X-band
*_TAU_01KM.LBL labels listed in index.tab into one directory:

    python3 -I scripts/discover.py <index.tab> <CORSS_8001_md5.txt> <label_dir> <out sources.tsv>

The selection rule lives in corss.select(); download.sh re-applies it to the
freshly fetched index and labels and fails if the result differs from the
committed sources.tsv.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corss  # noqa: E402


def main() -> int:
    index_tab, md5_txt, label_dir, out = map(Path, sys.argv[1:5])
    rows = corss.select(index_tab, md5_txt, label_dir)
    corss.write_sources(out, rows)
    total = sum(int(r["tab_size"]) for r in rows)
    nrows = sum(int(r["rows"]) for r in rows)
    print(f"events={len(rows)} tab_bytes={total} lbl_bytes={sum(int(r['lbl_size']) for r in rows)} rows={nrows}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
