#!/usr/bin/env python3
"""Pick evenly spaced eligible Guys MRA members from the probed header table.

Eligible = '-Guys-' member whose NIfTI-1 header has datatype 4 / bitpix 16,
dims 3,512,512,100, pixdim 0.46875 x 0.46875 x 0.8 mm (|dz-0.8| < 1e-5,
float rounding only), scl_slope 1 and scl_inter 0, vox_offset 352.
Members with non-unit scl_slope (Philips-rescaled exports) or 0.488 mm
in-plane spacing are excluded as a different regime.

Usage: select_members.py <members.tsv> <guys_headers.tsv> <count> <out.tsv>
"""
from __future__ import annotations

import csv
import re
import sys


def eligible(h: dict) -> bool:
    px = [float(v) for v in h["pixdim"].split(",")]
    return (
        h["magic"] == "n+1"
        and h["dim"] == "3,512,512,100"
        and h["datatype"] == "4"
        and h["bitpix"] == "16"
        and px[0] == 0.46875
        and px[1] == 0.46875
        and abs(px[2] - 0.8) < 1e-5
        and h["scl_slope"] == "1"
        and h["scl_inter"] == "0"
        and h["vox_offset"] == "352"
    )


def main() -> None:
    members_path, headers_path, count, out_path = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
    with open(members_path, newline="", encoding="ascii") as handle:
        members = {r["name"]: r for r in csv.DictReader(handle, delimiter="\t")}
    with open(headers_path, newline="", encoding="ascii") as handle:
        headers = list(csv.DictReader(handle, delimiter="\t"))
    pool = [h for h in headers if eligible(h)]
    pool.sort(key=lambda h: h["name"])
    print(f"guys={len(headers)} eligible={len(pool)} excluded={len(headers) - len(pool)}")
    n = len(pool)
    picks = [pool[round(i * (n - 1) / (count - 1))] for i in range(count)]
    assert len({p["name"] for p in picks}) == count
    with open(out_path, "w", encoding="ascii") as out:
        out.write("name\tsubject\tsession\theader_offset\tdata_offset\tsize\tmtime\tsha256\n")
        for p in picks:
            m = members[p["name"]]
            match = re.fullmatch(r"(IXI\d{3})-Guys-(\d{4})-MRA\.nii\.gz", p["name"])
            assert match, p["name"]
            out.write("\t".join([p["name"], match.group(1), match.group(2), m["header_offset"],
                                 m["data_offset"], m["size"], m["mtime"], "-"]) + "\n")
    print(f"selected={count} compressed_bytes={sum(int(members[p['name']]['size']) for p in picks)}")


if __name__ == "__main__":
    main()
