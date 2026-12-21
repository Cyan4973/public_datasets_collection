#!/usr/bin/env python3
"""Author-time selection for ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16.

Reads GSE36133 filelist.txt and a directory of 4096-byte gzip prefixes of every
per-GSM CEL.gz (fetched by discover.sh), classifies each file's format, writes
scripts/header_probe.tsv (all 917 GSMs) and scripts/pinned_files.tsv (the
selected GCOS v4 GSMs). Selection: v4 GSMs sorted by numeric accession, take
index floor(i * n_v4 / count) for i in 0..count-1. Pure stdlib, no network.
"""
from __future__ import annotations

import argparse
import re
import struct
import sys
import zlib
from pathlib import Path

EXPECTED_PARAMS_PREFIX = "Percentile:75;CellMargin:2;"


def classify(prefix: bytes) -> tuple[str, str]:
    data = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(prefix)
    if data[:1] == b";":
        return "calvin_agcc", "magic=0x3b"
    if data[:5] == b"[CEL]":
        return "text_v3", "magic=[CEL]"
    magic, version, cols, rows, ncells, hlen = struct.unpack_from("<6i", data, 0)
    if magic != 64 or version != 4:
        return "unknown", f"magic={magic} version={version}"
    header = data[24 : 24 + hlen].decode("latin-1")
    pos = 24 + hlen
    (alen,) = struct.unpack_from("<i", data, pos)
    alg = data[pos + 4 : pos + 4 + alen].decode("latin-1")
    pos += 4 + alen
    (plen,) = struct.unpack_from("<i", data, pos)
    params = data[pos + 4 : pos + 4 + plen].decode("latin-1")
    pos += 4 + plen
    margin, n_out, n_mask, n_sub = struct.unpack_from("<4i", data, pos)
    chip = re.search(r"(\S+)\.1sq", header)
    ok = (
        cols == 1164 and rows == 1164 and ncells == 1164 * 1164
        and alg == "Percentile" and params.startswith(EXPECTED_PARAMS_PREFIX)
        and "AlgVersion:6.0" in params and chip is not None
        and chip.group(1) == "HG-U133_Plus_2" and margin == 2
        and n_mask == 0 and n_sub == 0
    )
    detail = f"n_outliers={n_out}"
    return ("gcos_v4" if ok else "gcos_v4_nonconforming"), detail


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--filelist", required=True)
    ap.add_argument("--heads", required=True)
    ap.add_argument("--probe-out", required=True)
    ap.add_argument("--pins-out", required=True)
    ap.add_argument("--count", type=int, default=80)
    a = ap.parse_args()
    sizes: dict[str, int] = {}
    for line in Path(a.filelist).read_text().splitlines():
        f = line.split("\t")
        if f[0] == "File" and f[1].endswith(".CEL.gz"):
            sizes[f[1][: -len(".CEL.gz")]] = int(f[3])
    gsms = sorted(sizes, key=lambda g: int(g[3:]))
    rows = []
    for g in gsms:
        fmt, detail = classify((Path(a.heads) / f"{g}.bin").read_bytes())
        rows.append((g, sizes[g], fmt, detail))
    with open(a.probe_out, "w") as fh:
        fh.write("gsm\tsize_bytes\tformat\tdetail\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    v4 = [r for r in rows if r[2] == "gcos_v4"]
    sel = [v4[i * len(v4) // a.count] for i in range(a.count)]
    with open(a.pins_out, "w") as fh:
        fh.write("gsm\tfile_name\tsize_bytes\tsha256\n")
        for g, size, _, _ in sel:
            fh.write(f"{g}\t{g}.CEL.gz\t{size}\t\n")
    counts: dict[str, int] = {}
    for r in rows:
        counts[r[2]] = counts.get(r[2], 0) + 1
    print(f"gsms={len(rows)} formats={counts} selected={len(sel)} bytes={sum(r[1] for r in sel)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
