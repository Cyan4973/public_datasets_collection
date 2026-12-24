#!/usr/bin/env python3
"""Synthetic self-test of gcpq: hand-encode Parquet column chunks (Thrift
compact page headers, RLE/bit-packed definition levels, BYTE_STREAM_SPLIT
FLOAT values, PLAIN / RLE_DICTIONARY BYTE_ARRAY and INT64 values, v1 and v2
data pages, ZSTD and uncompressed codecs) and check that gcpq decodes them
back exactly. Exits non-zero on any mismatch."""

from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gcpq  # noqa: E402

try:
    from compression import zstd as _zstd  # type: ignore
except ImportError:
    _zstd = None


# ------------------------------------------------------- thrift writer ----


def uvarint(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def zz(v):
    return uvarint((v << 1) ^ (v >> 63))


def tstruct(fields):
    """fields: list of (fid, kind, value); kind in i32/bool/struct."""
    out = bytearray()
    last = 0
    for fid, kind, val in sorted(fields):
        if kind == "i32":
            t, body = 5, zz(val)
        elif kind == "bool":
            t, body = (1 if val else 2), b""
        elif kind == "struct":
            t, body = 12, tstruct(val)
        else:
            raise ValueError(kind)
        delta = fid - last
        if 0 < delta <= 15:
            out.append((delta << 4) | t)
        else:
            out.append(t)
            out += zz(fid)
        out += body
        last = fid
    out.append(0)
    return bytes(out)


# ----------------------------------------------------- level encoders ----


def rle_hybrid_encode(values, bit_width, rng):
    """Mix RLE runs and bit-packed groups of 8 (the last group zero-padded)."""
    out = bytearray()
    i = 0
    n = len(values)
    bw_bytes = (bit_width + 7) // 8
    while i < n:
        j = i
        while j < n and values[j] == values[i]:
            j += 1
        if j - i >= 8 and rng.random() < 0.8:
            out += uvarint((j - i) << 1)
            out += values[i].to_bytes(bw_bytes, "little") if bw_bytes else b""
            i = j
            continue
        groups = rng.randint(1, 3)
        take = values[i : i + 8 * groups]
        ng = (len(take) + 7) // 8
        padded = take + [0] * (8 * ng - len(take))
        out += uvarint((ng << 1) | 1)
        acc = 0
        for k, v in enumerate(padded):
            acc |= v << (k * bit_width)
        out += acc.to_bytes((8 * ng * bit_width + 7) // 8, "little")
        i += len(take)
    return bytes(out)


def compress(codec, data):
    if codec == 0:
        return data
    if _zstd is None:
        import subprocess

        return subprocess.run(["zstd", "-q", "-c"], input=data, stdout=subprocess.PIPE, check=True).stdout
    return _zstd.compress(data)


# ----------------------------------------------------- page builders ----


def bss(floats):
    raw = struct.pack(f"<{len(floats)}f", *floats)
    n = len(floats)
    return b"".join(bytes(raw[k::4]) for k in range(4))[: 4 * n]


def plain_values(ptype, vals):
    if ptype == gcpq.FLOAT:
        return struct.pack(f"<{len(vals)}f", *vals)
    if ptype == gcpq.INT64:
        return struct.pack(f"<{len(vals)}q", *vals)
    return b"".join(struct.pack("<I", len(v)) + v for v in vals)


def build_chunk(ptype, rows, codec, version, encoding, page_rows, rng, max_def=1):
    """rows: list of values or None. Returns (buf, info)."""
    buf = bytearray()
    unc_total = 0
    dictionary = None
    if encoding == 8:
        dictionary = sorted({r for r in rows if r is not None})
        index = {v: i for i, v in enumerate(dictionary)}
        body = plain_values(ptype, dictionary)
        comp = compress(codec, body)
        hdr = tstruct([(1, "i32", 2), (2, "i32", len(body)), (3, "i32", len(comp)),
                       (7, "struct", [(1, "i32", len(dictionary)), (2, "i32", 0)])])
        buf += hdr + comp
        unc_total += len(hdr) + len(body)
    for s in range(0, len(rows), page_rows):
        page = rows[s : s + page_rows]
        defs = [0 if v is None else 1 for v in page]
        present = [v for v in page if v is not None]
        if encoding == 9:
            vbytes = bss(present)
        elif encoding == 8:
            bw = max(1, (len(dictionary) - 1).bit_length())
            vbytes = bytes([bw]) + (rle_hybrid_encode([index[v] for v in present], bw, rng) if present else b"")
        else:
            vbytes = plain_values(ptype, present)
        lev = rle_hybrid_encode(defs, 1, rng) if max_def else b""
        if version == 1:
            body = (struct.pack("<I", len(lev)) + lev if max_def else b"") + vbytes
            comp = compress(codec, body)
            hdr = tstruct([(1, "i32", 0), (2, "i32", len(body)), (3, "i32", len(comp)),
                           (5, "struct", [(1, "i32", len(page)), (2, "i32", encoding), (3, "i32", 3), (4, "i32", 3)])])
            buf += hdr + comp
            unc_total += len(hdr) + len(body)
        else:
            comp = compress(codec, vbytes)
            hdr = tstruct([(1, "i32", 3), (2, "i32", len(lev) + len(vbytes)), (3, "i32", len(lev) + len(comp)),
                           (8, "struct", [(1, "i32", len(page)), (2, "i32", len(page) - len(present)),
                                          (3, "i32", len(page)), (4, "i32", encoding), (5, "i32", len(lev)),
                                          (6, "i32", 0), (7, "bool", True)])])
            buf += hdr + lev + comp
            unc_total += len(hdr) + len(lev) + len(vbytes)
    info = {"type": ptype, "max_def": max_def, "codec": codec, "num_values": len(rows),
            "uncompressed": unc_total, "length": len(buf), "null_count": sum(v is None for v in rows)}
    return bytes(buf), info


def same(a, b):
    if a is None or b is None:
        return a is b
    if isinstance(a, float):
        return struct.pack("<f", a) == struct.pack("<f", b)
    return a == b


def main():
    rng = random.Random(20261223)
    cases = 0
    for codec in (0, 6):
        for version in (1, 2):
            # FLOAT power-like column with null runs, zero runs, spikes, -0.0
            rows = []
            while len(rows) < 5000:
                kind = rng.random()
                if kind < 0.1:
                    rows += [None] * rng.randint(1, 40)
                elif kind < 0.25:
                    rows += [0.0] * rng.randint(1, 60)
                else:
                    rows += [float(rng.choice([rng.randint(0, 400), rng.randint(0, 2000), 65535])) for _ in range(rng.randint(1, 30))]
            rows[3] = -0.0
            rows[7] = 123.5
            rows[11] = 1.0e-7
            for page_rows in (1000, 777):
                buf, info = build_chunk(gcpq.FLOAT, rows, codec, version, 9, page_rows, rng)
                defs, vals = gcpq.decode_chunk(buf, info)
                got = gcpq.expand(defs, vals)
                if len(got) != len(rows) or not all(same(a, b) for a, b in zip(got, rows)):
                    raise SystemExit(f"FLOAT BSS mismatch codec={codec} v{version} page_rows={page_rows}")
                cases += 1
                # PLAIN FLOAT, required column
                req = [0.0 if v is None else v for v in rows]
                buf, info = build_chunk(gcpq.FLOAT, req, codec, version, 0, page_rows, rng, max_def=0)
                defs, vals = gcpq.decode_chunk(buf, info)
                if not all(same(a, b) for a, b in zip(gcpq.expand(defs, vals), req)):
                    raise SystemExit("PLAIN FLOAT mismatch")
                cases += 1
            # BYTE_ARRAY dictionary strings (athlete / activity ids)
            ids = []
            for a in range(7):
                ath = f"{rng.getrandbits(128):032x}".encode()
                for _ in range(rng.randint(1, 4)):
                    act = f"2019_{rng.randint(1, 12):02d}_{rng.randint(1, 28):02d}_08_00_00".encode()
                    ids += [ath + b"|" + act] * rng.randint(1, 900)
            for page_rows in (1024, 500):
                buf, info = build_chunk(gcpq.BYTE_ARRAY, ids, codec, version, 8, page_rows, rng)
                defs, vals = gcpq.decode_chunk(buf, info)
                if gcpq.expand(defs, vals) != ids:
                    raise SystemExit(f"BYTE_ARRAY dictionary mismatch codec={codec} v{version}")
                cases += 1
            # INT64 dictionary timestamps with nulls
            ts = [None if rng.random() < 0.05 else rng.choice([1_550_000_000_000_000 + k * 3_600_000_000 for k in range(50)]) for _ in range(3000)]
            buf, info = build_chunk(gcpq.INT64, ts, codec, version, 8, 640, rng)
            defs, vals = gcpq.decode_chunk(buf, info)
            if gcpq.expand(defs, vals) != ts:
                raise SystemExit("INT64 dictionary mismatch")
            cases += 1
    # corrupted chunk must be rejected
    rows = [float(i % 300) for i in range(2000)]
    buf, info = build_chunk(gcpq.FLOAT, rows, 6, 2, 9, 1000, rng)
    bad = bytearray(buf)
    bad[-5] ^= 0xFF
    try:
        gcpq.decode_chunk(bytes(bad), info)
    except Exception:
        cases += 1
    else:
        raise SystemExit("corrupted ZSTD page was not rejected")
    try:
        gcpq.decode_chunk(buf[:-1], info)
    except gcpq.ParquetError:
        cases += 1
    else:
        raise SystemExit("truncated chunk was not rejected")
    print(f"gcpq self-test OK ({cases} cases)")


if __name__ == "__main__":
    main()
