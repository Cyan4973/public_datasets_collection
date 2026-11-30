#!/usr/bin/env python3
"""Semantic validation of the two downloaded RFS-DSS strain-change HDF5 files.

Checks, per file: pinned size, HDF5 structure (root links, /data shape,
float32 LE datatype, chunk shape, deflate-only pipeline, complete chunk grid),
the data attributes (DataType=strain, DataUnitLabel=micro-strain, well name),
the depth axis end points, the pinned first/last UNIX time stamps, and that
row 0 (the first chunk row is decoded) is the all-zero reference scan while
row 1 is not all zero.  Exits non-zero on any deviation.
"""
from __future__ import annotations

import argparse
import array
import mmap
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dss_h5  # noqa: E402
from common import (DEPTH_FIRST_FT, DEPTH_LAST_FT, EXPECTED_DATA_ATTRS, FILES, NCOLS,  # noqa: E402
                    ROOT_LINKS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True)
    args = ap.parse_args()
    dl = Path(args.download_dir)
    for part, fname, size, nrows, chunk, t_first, t_last in FILES:
        path = dl / fname
        if path.stat().st_size != size:
            raise SystemExit(f"FATAL: {fname}: size {path.stat().st_size} != {size}")
        with open(path, "rb") as fh:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
            reader, links = dss_h5.open_file(mm)
            if sorted(links) != ROOT_LINKS:
                raise SystemExit(f"FATAL: {fname}: root links {sorted(links)}")
            ds = reader.dataset("data", links["data"])
            if ds.shape != (nrows, NCOLS) or ds.typecode != "f" or ds.element_size != 4:
                raise SystemExit(f"FATAL: {fname}: /data {ds.shape} {ds.typecode}")
            if ds.chunk_shape != chunk or [f[0] for f in ds.filters] != [dss_h5.FILTER_DEFLATE]:
                raise SystemExit(f"FATAL: {fname}: chunk {ds.chunk_shape} filters {ds.filters}")
            entries = reader.checked_chunk_entries(ds)
            attrs = reader.attributes(ds)
            for k, v in EXPECTED_DATA_ATTRS.items():
                if attrs.get(k) != v:
                    raise SystemExit(f"FATAL: {fname}: attribute {k}={attrs.get(k)!r}, expected {v!r}")
            dep_ds = reader.dataset("depth", links["depth"])
            depth = array.array("f", dss_h5.decode_1d(reader, dep_ds))
            if len(depth) != NCOLS or depth[0] != DEPTH_FIRST_FT or depth[-1] != DEPTH_LAST_FT:
                raise SystemExit(f"FATAL: {fname}: depth axis {len(depth)} {depth[0]}..{depth[-1]}")
            if reader.attributes(dep_ds).get("unit") != "ft":
                raise SystemExit(f"FATAL: {fname}: depth unit is not ft")
            stamps = array.array("d", dss_h5.decode_1d(reader, reader.dataset("stamps_unix", links["stamps_unix"])))
            if len(stamps) != nrows or int(stamps[0]) != t_first or int(stamps[-1]) != t_last:
                raise SystemExit(f"FATAL: {fname}: stamps {len(stamps)} {stamps[0]}..{stamps[-1]}")
            r0, nr, block = next(dss_h5.iter_row_blocks(reader, ds))
            rows = array.array("f", block)
            if r0 != 0 or rows[:NCOLS].count(0.0) != NCOLS:
                raise SystemExit(f"FATAL: {fname}: row 0 is not the all-zero reference scan")
            if rows[NCOLS : 2 * NCOLS].count(0.0) == NCOLS:
                raise SystemExit(f"FATAL: {fname}: row 1 is all zero")
            mm.close()
        print(f"ok {part}: {fname} size={size} data={ds.shape} chunks={len(entries)} "
              f"attrs={{DataType={attrs['DataType']}, DataUnitLabel={attrs['DataUnitLabel']}}} "
              f"depth={depth[0]}..{depth[-1]} ft stamps={int(stamps[0])}..{int(stamps[-1])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
