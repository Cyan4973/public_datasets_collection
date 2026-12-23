"""Offline self-test of the zip64 + MAT v5 decoding path on synthetic inputs.

Builds a synthetic MAT v5 file (miCOMPRESSED elements; t as miDOUBLE, ndt as a
double array stored as miINT32, vdat as miDOUBLE with a 4-char small-element
name, plus an extra variable after vdat), wraps it and a decoy member in a
zip64 archive (local headers with data descriptors, zip64 extra fields, zip64
EOCD record + locator), then checks that:
  * zipcd.parse_tail recovers offsets / sizes / CRCs and range ends,
  * zipcd.inflate_member reproduces the MAT bytes and rejects a bad CRC,
  * mat5z.get_variable finds 'vdat' by name with the right dims and bytes,
  * the independent reader in verify_samples.find_var agrees byte-for-byte,
  * zipcd.check_headers accepts a good 302 -> 206 header dump and rejects a
    changed ETag.

Usage: selftest.py <scratch_dir>
"""
import os
import random
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mat5z  # noqa: E402
import verify_samples  # noqa: E402
import zipcd  # noqa: E402


def elem(t, payload):
    n = len(payload)
    if n <= 4 and t != 14:
        return struct.pack("<HH", t, n) + payload.ljust(4, b"\0")
    return struct.pack("<II", t, n) + payload + b"\0" * ((-n) % 8)


def matrix(name, dims, cls, data_type, data):
    body = elem(6, struct.pack("<II", cls, 0))
    body += elem(5, struct.pack(f"<{len(dims)}i", *dims))
    body += elem(1, name.encode())
    body += elem(data_type, data)
    return struct.pack("<II", 14, len(body)) + body


def compressed(m):
    z = zlib.compress(m, 6)
    return struct.pack("<II", 15, len(z)) + z


def mat_file(vars_):
    hdr = b"MATLAB 5.0 MAT-file, Platform: MACI64, Created on: synthetic selftest".ljust(116, b" ")
    hdr += b"\0" * 8 + struct.pack("<H", 0x0100) + b"IM"
    return hdr + b"".join(compressed(v) for v in vars_)


def zip64(members):
    out = bytearray()
    cd = bytearray()
    for name, data in members:
        comp = zlib.compressobj(6, zlib.DEFLATED, -15)
        cdata = comp.compress(data) + comp.flush()
        crc = zlib.crc32(data) & 0xFFFFFFFF
        lho = len(out)
        nb = name.encode()
        lextra = struct.pack("<HHQQ", 1, 16, 0, 0)
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 45, 8, 8, 0, 0, 0, 0xFFFFFFFF, 0xFFFFFFFF,
                           len(nb), len(lextra)) + nb + lextra
        out += cdata
        out += struct.pack("<IIQQ", 0x08074B50, crc, len(cdata), len(data))
        cextra = struct.pack("<HHQQQ", 1, 24, len(data), len(cdata), lho)
        cd += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 45, 45, 8, 8, 0, 0, crc, 0xFFFFFFFF,
                          0xFFFFFFFF, len(nb), len(cextra), 0, 0, 0, 0, 0xFFFFFFFF) + nb + cextra
    cdoff = len(out)
    out += cd
    z64 = len(out)
    out += struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, len(members), len(members), len(cd), cdoff)
    out += struct.pack("<IIQI", 0x07064B50, 0, z64, 1)
    out += struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    return bytes(out)


def main():
    scratch = sys.argv[1]
    os.makedirs(scratch, exist_ok=True)
    rng = random.Random(7)
    nrow, ncol = 16, 5
    vd = [10 ** rng.uniform(-27, 0.7) if rng.random() > 0.1 else 1e-9 for _ in range(nrow * ncol)]
    vbytes = struct.pack(f"<{len(vd)}d", *vd)
    t = [6.4e8 + 10.0 * i for i in range(ncol)]
    mat = mat_file([
        matrix("t", [1, ncol], 6, 9, struct.pack(f"<{ncol}d", *t)),
        matrix("ndt", [1, ncol], 6, 5, struct.pack(f"<{ncol}i", *range(100, 100 + ncol))),
        matrix("vdat", [nrow, ncol], 6, 9, vbytes),
        matrix("x", [nrow, 1], 6, 5, struct.pack(f"<{nrow}i", *range(nrow))),
    ])
    name = "data/main_cases/reference/stn_data/sliprate_data_stn_2.mat"
    arc = zip64([("readme", b"decoy member\n" * 20), (name, mat),
                 ("data/main_cases/reference/stn_data/slip_data_stn_2.mat", b"decoy" * 50)])
    total = len(arc)
    tail = arc[-(len(arc) - 10):]
    ents, cdoff = zipcd.parse_tail(tail, total)
    sel = zipcd.selected(ents)
    assert len(sel) == 1 and sel[0][:3] == ("main_cases", "reference", 2), sel
    e = sel[0][3]
    assert e["usize"] == len(mat) and e["crc"] == zlib.crc32(mat) & 0xFFFFFFFF
    rng_bytes = arc[e["lho"]:e["range_end"] + 1]
    got = zipcd.inflate_member(rng_bytes, name, e["csize"], e["usize"], e["crc"])
    assert got == mat
    try:
        zipcd.inflate_member(rng_bytes, name, e["csize"], e["usize"], e["crc"] ^ 1)
        raise AssertionError("bad CRC accepted")
    except zipcd.ZipError:
        pass
    _hdr, v, allv = mat5z.get_variable(got, "vdat")
    assert [x["name"] for x in allv] == ["t", "ndt", "vdat", "x"]
    assert v["dims"] == [nrow, ncol] and v["data_type"] == 9 and v["data"] == vbytes
    nd = [x for x in allv if x["name"] == "ndt"][0]
    assert nd["data_type"] == 5 and nd["class"] == "double"
    flags, dims, rt, data = verify_samples.find_var(got, "vdat")
    assert flags & 0xFF == 6 and dims == [nrow, ncol] and rt == 9 and data == vbytes
    # header dump check
    hp = os.path.join(scratch, "hdr.txt")
    with open(hp, "w") as f:
        f.write("HTTP/2 302 \r\nlocation: https://example/x\r\n\r\n"
                "HTTP/2 206 \r\ncontent-range: bytes 10-19/100\r\netag: \"abc-1\"\r\n"
                "last-modified: Thu, 11 Dec 2025 17:31:07 GMT\r\n\r\n")
    zipcd.check_headers(hp, 10, 19, 100, '"abc-1"', "Thu, 11 Dec 2025 17:31:07 GMT")
    try:
        zipcd.check_headers(hp, 10, 19, 100, '"abc-2"', "Thu, 11 Dec 2025 17:31:07 GMT")
        raise AssertionError("changed ETag accepted")
    except zipcd.ZipError:
        pass
    print("selftest ok: zip64 central directory, member inflate/CRC, MAT v5 miCOMPRESSED vdat by name, "
          "independent reader agreement, HTTP header validation")


if __name__ == "__main__":
    main()
