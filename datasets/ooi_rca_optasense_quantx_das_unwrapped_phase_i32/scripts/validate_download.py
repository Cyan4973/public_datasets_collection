#!/usr/bin/env python3
"""Semantic validation of the downloaded resources (called by download.sh).

* the run-directory listing has the expected 2,399 .h5 files and each pinned
  file sits at its pinned listing index (the even spread is reproducible);
* the channel-location table lists loci 942..32459 contiguously;
* every HDF5 file passes build.open_checked: exact size, superblock EOF,
  /Acquisition and /Acquisition/Raw[0] attribute pins (32600 loci, 2.04 m
  spacing, 51.05 m gauge, 1 kHz pulse rate, 200 Hz output, unit
  'rad * 2PI/2^16', OptaSense IU Setup 1.7.3), RawData [32600, 12000] signed
  int32 LE, chunk (510, 128), shuffle+deflate, Dimensions = [locus, time],
  a complete 64 x 94 chunk grid, and RawDataTime spanning 12,000 x 5 ms
  starting within 2 min of the file-name time.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import optasense_h5 as h5  # noqa: E402
from common import FILES, GEOMETRY_FILE, RUN_FILE_COUNT  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--listing-only", action="store_true")
    args = ap.parse_args()
    dl = Path(args.download_dir)
    listing = (dl / "run_listing.html").read_text(errors="replace")
    names = sorted(set(re.findall(r'href="(North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz_[0-9T:-]+Z\.h5)"', listing)))
    if len(names) != RUN_FILE_COUNT:
        raise SystemExit(f"FATAL: run listing has {len(names)} .h5 files, expected {RUN_FILE_COUNT}")
    for idx, name, _size in FILES:
        if names[idx] != name:
            raise SystemExit(f"FATAL: listing index {idx} is {names[idx]}, expected {name}")
    print(f"listing ok: {len(names)} files, {names[0]} .. {names[-1]}; pinned picks at their indices")
    if args.listing_only:
        return 0
    build.check_geometry(dl / GEOMETRY_FILE)
    print("geometry ok: loci 942..32459")
    for _idx, name, size in FILES:
        try:
            fh, mm, reader, ds, info = build.open_checked(dl / name, size)
            reader.chunk_entries(ds)  # complete chunk grid
        except (build.BuildError, h5.H5Error) as exc:
            raise SystemExit(f"FATAL: {name}: {exc}")
        print(f"hdf5 ok: {name} RawDataTime[0]={info['raw_data_time_first_us']} "
              f"steps!=5ms={info['raw_data_time_steps_not_5000us']} uuid={info['acquisition_uuid']}")
        del reader, ds
        mm.close()
        fh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
