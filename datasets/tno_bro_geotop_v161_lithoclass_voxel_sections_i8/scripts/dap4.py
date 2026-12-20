#!/usr/bin/env python3
"""Minimal pure-stdlib decoder for a single-variable OPeNDAP DAP4 data response
(application/vnd.opendap.dap4.data) holding one Int16 array.

Wire format (DAP4 spec section 'Chunked data', as served by this Hyrax):
  - a stream of chunks, each preceded by a 4-byte header that is one uint32
    whose top byte holds flags (0x01 END / last chunk, 0x02 ERROR,
    0x04 little-endian data) and whose low 24 bits hold the payload length.
    Hyrax at dinodata.nl writes that uint32 little-endian (first header bytes
    `25 09 00 04` = flags 0x04, length 0x000925); the decoder determines the
    header byte order from the first header and then keeps it fixed.
  - the first chunk is the DMR XML document (ends with CRLF);
  - the following chunks concatenate to the variable payload: N Int16 values in
    the byte order given by the 0x04 flag, followed by a 4-byte CRC32 of those
    value bytes (same byte order).

`decode(raw)` returns (dmr_text, values_bytes_le, n_values) after validating
every structural invariant, including the CRC32; anything unexpected raises
ValueError. Run this file directly to execute the synthetic self-test.
"""
import re
import struct
import sys
import zlib

FLAG_END = 0x01
FLAG_ERR = 0x02
FLAG_LE = 0x04


def _hdr(b, order):
    (u,) = struct.unpack(order + "I", b)
    return u >> 24, u & 0xFFFFFF


def _pick_order(first4):
    cands = []
    for order in ("<", ">"):
        fl, ln = _hdr(first4, order)
        if fl & ~0x07 == 0 and ln > 0:
            cands.append(order)
    if len(cands) != 1:
        raise ValueError(f"ambiguous or invalid first chunk header {first4.hex()}")
    return cands[0]


def decode(raw):
    if len(raw) < 12:
        raise ValueError("response too short")
    order = _pick_order(raw[:4])
    pos = 0
    chunks = []
    data_flags = None
    ended = False
    while pos < len(raw):
        if pos + 4 > len(raw):
            raise ValueError("truncated chunk header")
        fl, ln = _hdr(raw[pos:pos + 4], order)
        if fl & ~0x07:
            raise ValueError(f"bad chunk flags {fl:#x} at {pos}")
        pos += 4
        if pos + ln > len(raw):
            raise ValueError(f"truncated chunk payload at {pos} len {ln}")
        payload = raw[pos:pos + ln]
        pos += ln
        if fl & FLAG_ERR:
            raise ValueError("server error chunk: " + payload[:500].decode("latin-1", "replace"))
        if chunks:
            le = bool(fl & FLAG_LE)
            if data_flags is None:
                data_flags = le
            elif ln and le != data_flags:
                raise ValueError("byte-order flag changes between data chunks")
        chunks.append(payload)
        if fl & FLAG_END:
            ended = True
            break
    if not ended:
        raise ValueError("no END chunk")
    if pos != len(raw):
        raise ValueError(f"{len(raw) - pos} trailing bytes after END chunk")
    if len(chunks) < 2:
        raise ValueError("no data chunks")
    dmr = chunks[0].decode("latin-1")
    if "<Dataset" not in dmr or "</Dataset>" not in dmr:
        raise ValueError("first chunk is not a DMR")
    vars_ = re.findall(r"<(Int8|UInt8|Int16|UInt16|Int32|UInt32|Float32|Float64)\s+name=\"([^\"]+)\">(.*?)</\1>", dmr, re.S)
    if len(vars_) != 1 or vars_[0][0] != "Int16":
        raise ValueError(f"expected exactly one Int16 variable in DMR, got {[(v[0], v[1]) for v in vars_]}")
    dims = [int(s) for s in re.findall(r"<Dim\s+size=\"(\d+)\"\s*/>", vars_[0][2])]
    n = 1
    for s in dims:
        n *= s
    body = b"".join(chunks[1:])
    if len(body) != 2 * n + 4:
        raise ValueError(f"payload {len(body)} B != 2*{n}+4 for dims {dims}")
    vals = body[:2 * n]
    o = "<" if data_flags else ">"
    (crc,) = struct.unpack(o + "I", body[2 * n:])
    if zlib.crc32(vals) & 0xFFFFFFFF != crc:
        raise ValueError("CRC32 mismatch")
    if o == ">":
        a = bytearray(vals)
        a[0::2], a[1::2] = vals[1::2], vals[0::2]
        vals = bytes(a)
    return dmr, vars_[0][1], dims, vals, n


def dmr_attr(dmr, name):
    m = re.search(r"<Attribute name=\"%s\" type=\"String\">\s*<Value>([^<]*)</Value>" % re.escape(name), dmr)
    return m.group(1) if m else None


# ----------------------------------------------------------------- self-test
def _encode(values, dims, var="lithok", order="<", data_le=True, chunk=1000):
    dmr = ('<?xml version="1.0" encoding="ISO-8859-1"?>\n<Dataset name="t">\n'
           f'    <Int16 name="{var}">\n' + "".join(f'        <Dim size="{d}"/>\n' for d in dims)
           + "    </Int16>\n</Dataset>\n\r\n").encode()
    o = "<" if data_le else ">"
    vb = struct.pack(o + "%dh" % len(values), *values)
    body = vb + struct.pack(o + "I", zlib.crc32(vb) & 0xFFFFFFFF)
    lef = FLAG_LE if data_le else 0
    out = [struct.pack(order + "I", (lef << 24) | len(dmr)), dmr]
    for i in range(0, len(body), chunk):
        part = body[i:i + chunk]
        out += [struct.pack(order + "I", (lef << 24) | len(part)), part]
    out += [struct.pack(order + "I", ((lef | FLAG_END) << 24) | 0)]
    return b"".join(out)


def selftest():
    import random
    rnd = random.Random(7)
    dims = [1, 37, 29]
    vals = [rnd.choice([-127, 0, 1, 2, 3, 5, 6, 7, 8, 9, 100]) for _ in range(37 * 29)]
    want = struct.pack("<%dh" % len(vals), *vals)
    for order in ("<", ">"):
        for data_le in (True, False):
            for chunk in (1, 7, 64, 100000):
                raw = _encode(vals, dims, order=order, data_le=data_le, chunk=chunk)
                dmr, var, d, vb, n = decode(raw)
                assert var == "lithok" and d == dims and n == len(vals) and vb == want, (order, data_le, chunk)
    raw = _encode(vals, dims)
    bad = bytearray(raw)
    bad[-20] ^= 1
    for b in (bytes(bad), raw[:-4], raw + b"\0"):
        try:
            decode(b)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupt input accepted")
    print("dap4 selftest ok")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] != "selftest":
        dmr, var, dims, vals, n = decode(open(sys.argv[1], "rb").read())
        print(var, dims, n)
    else:
        selftest()
