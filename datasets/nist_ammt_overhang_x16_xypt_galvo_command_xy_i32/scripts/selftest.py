#!/usr/bin/env python3
"""Synthetic self-test of the XYPT member reader and both decimal parsers.

Usage: selftest.py WORK_DIR

Builds raw-deflate ZIP members in memory (with a real local header) holding
tricky XYPT text, and checks that build.decode_layer and verify.derive_columns
both return the exact expected integer nanometres, that both reject malformed
tokens (5 or 7 decimals, '+', '_', exponent, spaces, missing field, int32
overflow, missing CRLF), and that CRC/size tampering is caught.  It also checks
that xypt_member.select and verify.load_selection agree.
"""

import os
import struct
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build  # noqa: E402
import verify  # noqa: E402
import xypt_member  # noqa: E402


def make_member(text, name="XYPT_L0007.csv"):
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = co.compress(text) + co.flush()
    crc = zlib.crc32(text)
    nb = name.encode()
    hdr = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 8, 0, 0, crc, len(comp), len(text), len(nb), 0)
    row = {"layer": "7", "member_name": name, "zip_name": "synthetic.zip", "zip_size": "0", "zip_sha256": "",
           "local_header_offset": "0", "compressed_size": str(len(comp)), "uncompressed_size": str(len(text)),
           "crc32": "%08x" % crc, "method": "8"}
    return hdr + nb + comp, row


def expect_fail(fn, label):
    try:
        fn()
    except (build.BuildError, xypt_member.MemberError, SystemExit, ValueError):
        return
    raise AssertionError("self-test: %s was accepted" % label)


def main(argv):
    work = argv[1]
    os.makedirs(work, exist_ok=True)
    good = [
        (b"0.000000", b"0.000000", b"0.000000", b"0.000000", 0, 0),
        (b"-0.000000", b"-0.000000", b"195.000000", b"2.000000", 0, 0),
        (b"-49.310000", b"16.810000", b"100.000000", b"0.000000", -49310000, 16810000),
        (b"-12.000001", b"0.000917", b"0.000000", b"2.000000", -12000001, 917),
        (b"2147.483647", b"-2147.483648", b"0.000000", b"0.000000", 2147483647, -2147483648),
        (b"007.000100", b"-0.999999", b"0.000000", b"0.000000", 7000100, -999999),
    ]
    # many rows so the stream spans several inflate chunks
    lines = []
    exp_x, exp_y = [], []
    for i in range(300000):
        x, y, p, t, ex, ey = good[i % len(good)]
        if i % len(good) == 3:
            ex = -12000001 + i
            x = b"-%d.%06d" % (abs(ex) // 1000000, abs(ex) % 1000000)
        lines.append(b"%s, %s, %s, %s\r\n" % (x, y, p, t))
        exp_x.append(ex)
        exp_y.append(ey)
    text = b"".join(lines)
    member, row = make_member(text)
    cols, pc, tc = build.decode_layer(member, row)
    assert cols["x"].tolist() == exp_x, "build X mismatch"
    assert cols["y"].tolist() == exp_y, "build Y mismatch"
    path = os.path.join(work, "selftest.member")
    with open(path, "wb") as f:
        f.write(member)
    vtext = verify.inflate_member(path, row)
    vx, vy = verify.derive_columns(vtext)
    assert vx == exp_x and vy == exp_y, "verify columns mismatch"
    info = xypt_member.check_member(member, row)
    assert info["uncompressed_size"] == len(text)

    bad_lines = [
        b"1.00000, 0.000000, 0.000000, 0.000000\r\n",
        b"1.0000000, 0.000000, 0.000000, 0.000000\r\n",
        b"+1.000000, 0.000000, 0.000000, 0.000000\r\n",
        b"1_0.000000, 0.000000, 0.000000, 0.000000\r\n",
        b"1e3.000000, 0.000000, 0.000000, 0.000000\r\n",
        b" 1.000000, 0.000000, 0.000000, 0.000000\r\n",
        b"1.000000,0.000000, 0.000000, 0.000000\r\n",
        b"1.000000, 0.000000, 0.000000\r\n",
        b"2147.483648, 0.000000, 0.000000, 0.000000\r\n",
        b"0.000000, -2147.483649, 0.000000, 0.000000\r\n",
        b".000000, 0.000000, 0.000000, 0.000000\r\n",
        b"1.000000, 0.000000, 0.000000, 0.000000\n",
        b"1.000000, 0.000000, 0.000000, 0.000000",
    ]
    for k, bl in enumerate(bad_lines):
        t2 = lines[0] + bl + lines[1]
        m2, r2 = make_member(t2)
        expect_fail(lambda: build.decode_layer(m2, r2), "build bad line %d" % k)
        p2 = os.path.join(work, "selftest_bad.member")
        with open(p2, "wb") as f:
            f.write(m2)
        expect_fail(lambda: verify.derive_columns(verify.inflate_member(p2, r2)), "verify bad line %d" % k)

    # tampering: wrong CRC, wrong size, truncated data, wrong name
    r3 = dict(row, crc32="%08x" % (int(row["crc32"], 16) ^ 1))
    expect_fail(lambda: list(xypt_member.iter_text_chunks(member, r3)), "crc tamper")
    expect_fail(lambda: list(xypt_member.iter_text_chunks(member[:-10], row)), "truncation")
    r4 = dict(row, member_name="XYPT_L0008.csv")
    expect_fail(lambda: list(xypt_member.iter_text_chunks(member, r4)), "name tamper")
    flipped = bytearray(member)
    flipped[len(flipped) // 2] ^= 0x55
    expect_fail(lambda: list(xypt_member.iter_text_chunks(bytes(flipped), row)), "payload corruption")

    recipe = os.path.dirname(HERE)
    a = [int(r["layer"]) for r in xypt_member.select(xypt_member.read_members(os.path.join(recipe, "members.tsv")))]
    b = [int(r["layer"]) for r in verify.load_selection(recipe)]
    assert a == b == verify.EXPECTED_LAYERS, "selection disagreement"
    os.remove(path)
    print("selftest ok: %d synthetic rows exact in both parsers; %d malformed variants and 4 tamper cases rejected; "
          "selection = %d layers" % (len(lines), len(bad_lines), len(a)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
