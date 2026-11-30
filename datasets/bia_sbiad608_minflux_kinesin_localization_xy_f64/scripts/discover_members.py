#!/usr/bin/env python3
"""Documentation of how scripts/members.tsv was resolved (run once, 2026-11-30).

Not part of download/build. For each of the four set zips it range-reads the
zip tail (EOCD + central directory), then for every .npy member range-reads the
local header plus <= 60 kB of Deflate data, inflates it partially, parses the
npy header (npy_struct.read_header) and the first few hundred records to
confirm itr[k].itr == k (last index 3), valid z == 0.0, and the schema split.
Network I/O uses curl (subprocess), consistent with the repository rules.

usage: discover_members.py OUT_TSV
"""
from __future__ import annotations

import concurrent.futures as cf
import io
import os
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from npy_struct import read_header  # noqa: E402

BASE = "https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/608/S-BIAD608/Files/Astra_upload_files/"
ZIPS = {"06_FullLength.zip": 125764435, "07_K560N_U2OS.zip": 1293711355,
        "08_K560N_neuron.zip": 91107697, "09_K560C_U2OS_8nm_steps.zip": 39160622}


def rng(url, a, b):
    for _ in range(8):
        d = subprocess.run(["curl", "-sfL", "--max-time", "60", "-r", f"{a}-{b}", url], capture_output=True).stdout
        if len(d) == b - a + 1:
            return d
    raise SystemExit(f"range read failed {url} {a}-{b}")


def central_directory(zname, total):
    tail = rng(BASE + zname, total - 200000, total - 1)
    base = total - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    n, cdsize, cdoff = struct.unpack("<HII", tail[i + 10:i + 20])
    p = cdoff - base
    out = []
    for _ in range(n):
        (sig, _, _, _, meth, _, _, crc, cs, us, fnl, exl, cml, _, _, _, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        assert sig == 0x02014B50
        name = tail[p + 46:p + 46 + fnl].decode()
        out.append((name, meth, cs, us, crc, lho))
        p += 46 + fnl + exl + cml
    return out


def probe(job):
    zname, (name, meth, cs, us, crc, lho) = job
    n = min(cs, 60000) + 30 + len(name.encode()) + 200
    d = rng(BASE + zname, lho, lho + n - 1)
    assert d[:4] == b"PK\x03\x04" and meth == 8
    fnl, exl = struct.unpack("<HH", d[26:30])
    raw = zlib.decompressobj(-15).decompress(d[30 + fnl + exl:])
    info = read_header(io.BytesIO(raw))
    f = info["fields"]
    ioff, _, shape, es = f["itr"]
    last = shape[0] - 1
    k = 0
    for k in range((len(raw) - info["header_bytes"]) // info["itemsize"]):
        b = info["header_bytes"] + k * info["itemsize"]
        for m in range(shape[0]):
            assert struct.unpack_from("<i", raw, b + f["itr.itr"][0] + m * es)[0] == m
        if raw[b + f["vld"][0]]:
            assert struct.unpack_from("<d", raw, b + f["itr.loc"][0] + last * es + 16)[0] == 0.0
    assert info["header_bytes"] + info["n_records"] * info["itemsize"] == us
    schema = {830: "imspector_2022_830B", 718: "imspector_2021_718B"}[info["itemsize"]]
    return [zname, name, cs, us, crc, lho, schema, info["itemsize"], info["n_records"], last]


def main():
    jobs = []
    for zname, total in ZIPS.items():
        for e in central_directory(zname, total):
            if e[0].endswith(".npy"):
                jobs.append((zname, e))
    with cf.ThreadPoolExecutor(6) as ex:
        rows = list(ex.map(probe, jobs))
    rows.sort(key=lambda r: (r[0], r[1]))
    with open(sys.argv[1], "w", encoding="utf-8") as fo:
        fo.write("# Pinned npy members of the four S-BIAD608 2-D live-cell set zips "
                 "(central directory + npy header probe, 2026-11-30).\n")
        fo.write("zip\tmember\tcompressed_size\tuncompressed_size\tcrc32\tlocal_header_offset\tschema\t"
                 "itemsize\tn_records\tlast_itr_index\n")
        for r in rows:
            fo.write("\t".join(map(str, r)) + "\n")
    print(f"{len(rows)} members")


if __name__ == "__main__":
    main()
