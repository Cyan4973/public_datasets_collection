#!/usr/bin/env python3
"""Synthetic self-test of hsmv_avi.py: builds an SCA-shaped AVI header range,
an idx1 tail and a frame chunk in memory, checks the parser accepts them and
rejects the mutations that the recipe must catch."""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hsmv_avi as H  # noqa: E402


def chunk(fcc, payload):
    pad = b"\0" if len(payload) & 1 else b""
    return fcc + struct.pack("<I", len(payload)) + payload + pad


def lst(kind, body):
    return b"LIST" + struct.pack("<I", 4 + len(body)) + kind + body


def make(bits=8, palette_bad=False, frames=901, us=33333, height=1024):
    avih = struct.pack("<10I", us, 0, 0, 0x10, frames, 0, 1, H.FRAME_BYTES, 1280, 1024) + b"\0" * 16
    strh = b"vids" + b"DIB " + b"\0" * 48
    pal = bytearray()
    for k in range(256):
        pal += bytes((k, k, k, 0))
    if palette_bad:
        pal[4 * 77] = 78
    strf = struct.pack("<IiiHHIIiiII", 40, 1280, height, 1, bits, 0, H.FRAME_BYTES, 0, 0, 256, 0) + bytes(pal)
    hdrl = lst(b"hdrl", chunk(b"avih", avih) + lst(b"strl", chunk(b"strh", strh) + chunk(b"strf", strf)))
    head = b"AVI " + hdrl
    junk_len = 4084 - 12 - len(hdrl) - 8
    head += chunk(b"JUNK", b"\0" * junk_len)
    movi_size = 4 + 8 + H.N_FRAMES * H.CHUNK_BYTES
    movi_hdr = b"LIST" + struct.pack("<I", movi_size) + b"movi"
    first = movi_hdr + b"00dc" + struct.pack("<I", 0) + b"00db" + struct.pack("<I", H.FRAME_BYTES)
    idx = b"".join(struct.pack("<4sIII", b"00db", 16, 4, 0) if i == 0 else
                   struct.pack("<4sIII", b"00db", 16, 12 + (i - 1) * H.CHUNK_BYTES, H.FRAME_BYTES)
                   for i in range(901))
    idx1 = b"idx1" + struct.pack("<I", len(idx)) + idx
    riff_size = len(head) + 8 + movi_size + len(idx1)
    buf = b"RIFF" + struct.pack("<I", riff_size) + head + first
    buf = buf + b"\x21" * (8192 - len(buf))
    return buf, idx1 + b"\x20" * 384


def expect_fail(fn, label):
    try:
        fn()
    except H.AviError:
        return
    raise SystemExit("selftest: %s was not rejected" % label)


def main():
    hdr, tail = make()
    info = H.parse_header(hdr)
    assert info["movi_fourcc"] == 4092 and info["first_frame"] == 4104, info
    assert info["idx1_pos"] == 4104 + 900 * H.CHUNK_BYTES and info["bottom_up"], info
    frames, n = H.parse_idx1(tail, info["movi_fourcc"])
    assert n == 8 + 901 * 16 and info["idx1_pos"] + n == info["riff_end"]
    assert frames[225] == 4104 + 225 * H.CHUNK_BYTES and frames[675] == 4104 + 675 * H.CHUNK_BYTES
    expect_fail(lambda: H.parse_header(make(bits=24)[0]), "24-bit strf")
    expect_fail(lambda: H.parse_header(make(palette_bad=True)[0]), "non-identity palette")
    expect_fail(lambda: H.parse_header(make(frames=900)[0]), "avih frame count")
    expect_fail(lambda: H.parse_header(make(us=16666)[0]), "60 fps avih")
    bad = bytearray(hdr)
    bad[4104:4108] = b"00dc"
    expect_fail(lambda: H.parse_header(bytes(bad)), "missing first 00db")
    badt = bytearray(tail)
    struct.pack_into("<I", badt, 8 + 16 * 300 + 12, 1000)
    expect_fail(lambda: H.parse_idx1(bytes(badt), 4092), "short idx1 frame")
    expect_fail(lambda: H.parse_idx1(b"JUNK" + tail[4:], 4092), "idx1 fourcc")
    # frame chunk + degeneracy rules
    payload = bytes((32 + (i * 7919) % 40) & 0xFF for i in range(H.FRAME_BYTES))
    st = H.frame_stats(payload)
    assert st["distinct"] == 40 and st["min"] == 32 and st["max"] == 71, st
    H.check_degenerate(st, "synthetic")
    expect_fail(lambda: H.check_degenerate(H.frame_stats(bytes(H.FRAME_BYTES)), "x"), "constant frame")
    print("selftest ok")


if __name__ == "__main__":
    main()
