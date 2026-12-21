#!/usr/bin/env python3
"""Turn a pinned git tree listing plus 128-byte .vox header probes into sources.tsv.

Used only by discover.sh (documentation of how the pinned file list was
resolved); download/build/verify read the committed sources.tsv.

Inputs:
  --tree   output of `git ls-tree <commit> vox/` (mode, type, blob sha1, path)
  --heads  directory with <name>.bin (first 128 bytes) and <name>.hdr (HTTP
           response headers carrying Content-Range with the total size)
Selection rule: keep every vox/*.vox file whose single XYZI chunk declares at
least MIN_SOLID voxels.
"""
from __future__ import annotations

import argparse
import re
import struct
from pathlib import Path

MIN_SOLID = 1000


def parse_head(b: bytes) -> tuple[int, list[str], tuple[int, int, int], int]:
    if b[:4] != b"VOX ":
        raise ValueError("bad magic")
    version = struct.unpack_from("<i", b, 4)[0]
    if b[8:12] != b"MAIN":
        raise ValueError("no MAIN")
    p = 20
    ids: list[str] = []
    size = None
    n = None
    while p + 12 <= len(b):
        cid = b[p:p + 4]
        cs, ch = struct.unpack_from("<ii", b, p + 4)
        ids.append(cid.decode("latin1"))
        if cid == b"SIZE":
            size = struct.unpack_from("<iii", b, p + 12)
        if cid == b"XYZI":
            n = struct.unpack_from("<i", b, p + 12)[0]
            break
        p += 12 + cs + ch
    if size is None or n is None:
        raise ValueError("SIZE/XYZI not found in header window")
    return version, ids, size, n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--heads", required=True)
    ap.add_argument("--output", required=True)
    a = ap.parse_args()
    rows = []
    total = 0
    for line in Path(a.tree).read_text().splitlines():
        meta, path = line.split("\t")
        _mode, kind, blob = meta.split()
        if kind != "blob" or not path.startswith("vox/") or not path.endswith(".vox"):
            continue
        name = path[4:]
        total += 1
        head = (Path(a.heads) / f"{name}.bin").read_bytes()
        hdr = (Path(a.heads) / f"{name}.hdr").read_text()
        m = re.search(r"content-range: bytes \d+-\d+/(\d+)", hdr, re.I)
        if not m:
            raise SystemExit(f"no Content-Range for {name}")
        version, ids, (x, y, z), n = parse_head(head)
        if version != 150 or ids != ["SIZE", "XYZI"]:
            raise SystemExit(f"unexpected header for {name}: v{version} {ids}")
        if n >= MIN_SOLID:
            rows.append((name, int(m.group(1)), blob, x, y, z, n))
    rows.sort()
    with open(a.output, "w") as f:
        f.write("file\tsize_bytes\tgit_blob_sha1\tsize_x\tsize_y\tsize_z\txyzi_voxels\n")
        for r in rows:
            f.write("\t".join(str(v) for v in r) + "\n")
    print(f"vox_files_in_tree={total} selected={len(rows)} bytes={sum(r[1] for r in rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
