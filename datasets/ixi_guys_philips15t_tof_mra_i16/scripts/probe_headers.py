#!/usr/bin/env python3
"""Probe the NIfTI-1 header of every Guys member of IXI-MRA.tar.

For each '-Guys-' member in the tar inventory written by discover_tar.py,
range-fetch only the first 8 KiB of the gzip member, inflate the 352-byte
NIfTI-1 header, and record datatype, bitpix, dims, pixdim, scl_slope,
scl_inter, vox_offset and qform/sform codes. No voxel payload is fetched.

Usage: probe_headers.py <url> <members.tsv> <out.tsv>
"""
from __future__ import annotations

import csv
import struct
import subprocess
import sys
import time
import zlib


def fetch(url: str, start: int, length: int) -> bytes:
    for attempt in range(6):
        proc = subprocess.run(
            ["curl", "-sS", "-fL", "--max-time", "60", "-r", f"{start}-{start + length - 1}", url],
            capture_output=True,
        )
        if proc.returncode == 0 and len(proc.stdout) == length:
            return proc.stdout
        time.sleep(2 + 3 * attempt)
    raise SystemExit(f"range fetch failed at {start}")


def nifti_header(gz_prefix: bytes) -> dict:
    if gz_prefix[:2] != b"\x1f\x8b":
        raise ValueError("missing gzip magic")
    raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(gz_prefix, 352)
    if len(raw) < 352:
        raise ValueError("short header")
    sizeof_hdr = struct.unpack_from("<i", raw, 0)[0]
    if sizeof_hdr != 348:
        raise ValueError(f"not little-endian NIfTI-1 (sizeof_hdr={sizeof_hdr})")
    dim = struct.unpack_from("<8h", raw, 40)
    datatype, bitpix = struct.unpack_from("<hh", raw, 70)
    pixdim = struct.unpack_from("<8f", raw, 76)
    vox_offset, scl_slope, scl_inter = struct.unpack_from("<fff", raw, 108)
    qform_code, sform_code = struct.unpack_from("<hh", raw, 252)
    magic = raw[344:348]
    return {
        "magic": magic.rstrip(b"\0").decode("ascii", "replace"),
        "dim": ",".join(str(d) for d in dim[: dim[0] + 1]),
        "datatype": datatype,
        "bitpix": bitpix,
        "pixdim": ",".join(f"{p:.6g}" for p in pixdim[1 : dim[0] + 1]),
        "qfac": f"{pixdim[0]:g}",
        "vox_offset": f"{vox_offset:g}",
        "scl_slope": f"{scl_slope:g}",
        "scl_inter": f"{scl_inter:g}",
        "qform_code": qform_code,
        "sform_code": sform_code,
    }


def main() -> None:
    url, members_path, out_path = sys.argv[1:4]
    with open(members_path, newline="", encoding="ascii") as handle:
        members = [r for r in csv.DictReader(handle, delimiter="\t") if "-Guys-" in r["name"]]
    fields = ["name", "data_offset", "size", "magic", "dim", "datatype", "bitpix", "pixdim", "qfac",
              "vox_offset", "scl_slope", "scl_inter", "qform_code", "sform_code"]
    with open(out_path, "w", newline="", encoding="ascii") as out:
        writer = csv.DictWriter(out, fieldnames=fields, delimiter="\t")
        writer.writeheader()
        for i, row in enumerate(members, 1):
            prefix = fetch(url, int(row["data_offset"]), 8192)
            hdr = nifti_header(prefix)
            writer.writerow({"name": row["name"], "data_offset": row["data_offset"], "size": row["size"], **hdr})
            if i % 50 == 0:
                print(f"probed={i}", flush=True)
    print(f"done probed={len(members)}")


if __name__ == "__main__":
    main()
