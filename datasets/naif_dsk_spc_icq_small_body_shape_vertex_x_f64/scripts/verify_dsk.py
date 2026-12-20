"""Independent DSK type-2 vertex-X re-derivation for verify.sh.

Deliberately does not import das_dsk.py / dsk_check.py: it re-implements the
DAS address mapping as an explicit per-type list of physical record numbers
(one entry per logical record) and pulls X words straight out of the file
bytes with struct, rather than through array/byteswap.
"""
from __future__ import annotations

import struct

REC = 1024
PER_REC = {1: 1024, 2: 128, 3: 256}


def record_map(blob: bytes):
    fmt = blob[84:92]
    if fmt == b"BIG-IEEE":
        e = ">"
    elif fmt == b"LTL-IEEE":
        e = "<"
    else:
        raise ValueError(f"unknown format {fmt!r}")
    if blob[0:7] != b"DAS/DSK":
        raise ValueError("not DAS/DSK")
    nrr, _, ncr, _ = struct.unpack_from(e + "4i", blob, 68)
    recs = {1: [], 2: [], 3: []}
    d = 2 + nrr + ncr
    nxt_type = {1: 2, 2: 3, 3: 1}
    prv_type = {1: 3, 2: 1, 3: 2}
    hops = 0
    while d > 0:
        hops += 1
        if hops > 100000:
            raise ValueError("directory loop")
        w = struct.unpack_from(e + "256i", blob, (d - 1) * REC)
        t = w[8]
        cur = d + 1
        i = 9
        first = True
        while i < 256 and w[i] != 0:
            c = w[i]
            if not first:
                t = nxt_type[t] if c > 0 else prv_type[t]
            first = False
            recs[t].extend(range(cur, cur + abs(c)))
            cur += abs(c)
            i += 1
        d = w[1]
    return e, recs


def word_offset(recs, t, addr):
    k, j = divmod(addr - 1, PER_REC[t])
    size = 8 if t == 2 else 4
    return (recs[t][k] - 1) * REC + j * size


def read_int(blob, e, recs, addr):
    return struct.unpack_from(e + "i", blob, word_offset(recs, 3, addr))[0]


def read_dp(blob, e, recs, addr):
    return struct.unpack_from(e + "d", blob, word_offset(recs, 2, addr))[0]


def derive_x(blob: bytes):
    """Return (header dict, list of X doubles) for a single-segment DSK type-2 file."""
    e, recs = record_map(blob)
    first_descr = read_int(blob, e, recs, 2)
    descr = [read_int(blob, e, recs, first_descr + i) for i in range(8)]
    if descr[1] > 0:
        raise ValueError("more than one DLA segment")
    ibase, dbase = descr[2], descr[4]
    nv = read_int(blob, e, recs, ibase + 1)
    np_ = read_int(blob, e, recs, ibase + 2)
    dtype = read_dp(blob, e, recs, dbase + 4)
    center = read_dp(blob, e, recs, dbase + 2)
    bounds = [read_dp(blob, e, recs, dbase + 25 + i) for i in range(6)]
    xs = []
    base = dbase + 35  # 24 descriptor + 6 bounds + 3 origin + 1 voxel size
    per = PER_REC[2]
    unpack = struct.unpack_from
    fmt = e + "d"
    dp_recs = recs[2]
    for i in range(nv):
        a = base + 3 * i - 1
        k, j = divmod(a, per)
        xs.append(unpack(fmt, blob, (dp_recs[k] - 1) * REC + 8 * j)[0])
    return {"nv": nv, "np": np_, "data_type": dtype, "center": center, "bounds": bounds, "endian": e}, xs
