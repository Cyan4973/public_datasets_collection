#!/usr/bin/env python3
"""Build XRISM Resolve ITYPE samples from the downloaded cleaned event files.

Usage: build.py <recipe_dir> <data_root>
One sample = the ITYPE byte (FITS 1B, codes 0..7) of every row of one
observation's EVENTS table, in stored row (TIME) order, written as raw uint8.
"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xrism_cl as X  # noqa: E402

DATASET_ID = "heasarc_xrism_resolve_cleaned_event_itype_grade_u8"
SERIES_ID = "xrism_resolve_itype_u8"


def entropy(counts: list[int]) -> float:
    n = sum(counts)
    return -sum(c / n * math.log2(c / n) for c in counts if c)


def main() -> int:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    if sdir.exists():
        shutil.rmtree(sdir)
    sdir.mkdir(parents=True)
    idir.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)

    sources = [l.split("\t") for l in (recipe / "sources.tsv").read_text().splitlines() if l.strip() and not l.startswith("obsid\t")]
    index_rows, sel_rows = [], []
    total = [0] * (X.MAX_ITYPE + 1)
    total_bytes = 0
    for obsid, _obs_path, file, _size, _lm in sources:
        path = dl / file
        if not path.is_file():
            print(f"FATAL: missing download {path}")
            return 1
        buf = X.gunzip_full(path.read_bytes())
        h0, h1, it, counts, srt, ioff = X.extract(buf, obsid)
        del buf
        if sum(1 for c in counts if c) < 2:
            print(f"FATAL: obsid {obsid}: constant ITYPE stream {counts}")
            return 1
        name = f"{obsid}.u8"
        (sdir / name).write_bytes(it)
        total_bytes += len(it)
        total = [a + b for a, b in zip(total, counts)]
        obj = str(h1.get("OBJECT", h0.get("OBJECT", ""))).replace("\t", " ")
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(it),
            "value_count": len(it),
            "obsid": obsid,
            "object": obj,
            "min": min(v for v, c in enumerate(counts) if c),
            "max": max(v for v, c in enumerate(counts) if c),
            "itype_counts": counts,
            "sha256": hashlib.sha256(it).hexdigest(),
        })
        sel_rows.append([obsid, file, obj, str(h1.get("DATE-OBS", h0.get("DATE-OBS", ""))),
                         str(h1.get("PROCVER", h0.get("PROCVER", ""))), str(h1.get("FILTER", "")),
                         str(h1["NAXIS1"]), str(h1["NAXIS2"]), str(ioff), str(srt),
                         ",".join(map(str, counts)), f"{max(counts) / len(it):.4f}", f"{entropy(counts):.3f}"])
        print(f"obsid={obsid} object={obj!r} rows={len(it)} itype_offset={ioff} counts={counts} "
              f"time_sorted={srt} H0={entropy(counts):.3f}")

    with open(idir / "samples.jsonl", "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with open(fdir / "selection.tsv", "w") as f:
        f.write("obsid\tfile\tobject\tdate_obs\tprocver\tfilter\tnaxis1\tnaxis2\titype_offset\ttime_sorted\t"
                "itype_counts_0_7\tmodal_share\tentropy_bits\n")
        for r in sel_rows:
            f.write("\t".join(r) + "\n")
    print(f"samples={len(index_rows)} values={total_bytes} itype_counts={total} "
          f"modal_share={max(total) / total_bytes:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
