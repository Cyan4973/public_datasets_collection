#!/usr/bin/env python3
"""Synthetic self-test for the CXIDB 217 reader, de-interleave and verifier.

Writes small HDF5 files with the exact upstream structure (superblock v0,
symbol-table root, v1 object headers, contiguous DetAllType int16 with the shot
axis fastest, 4-byte EvtAllType/EngAllType) for a reduced pixel shape and N=3,
then checks that both the build path (cspad_h5 + cspad217.shot_of) and the
independent verifier path (verify_frames.locate_det/derive_shot) recover every
shot exactly, and that malformed variants are rejected.
"""
import os
import struct
import sys
import tempfile
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cspad217  # noqa: E402
import verify_frames  # noqa: E402
from cspad_h5 import H5Error, parse_layout  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
PIX = (2, 3, 5)
NPX = 30


def msg(mtype, body):
    body = body + b"\0" * (-len(body) % 8)
    return struct.pack("<HHB3x", mtype, len(body), 0) + body


def ohdr(msgs, pad=0):
    blob = b"".join(msgs) + b"\0" * pad
    return struct.pack("<BBHII4x", 1, 0, len(msgs), 1, len(blob)) + blob


def dspace(dims):
    return msg(1, struct.pack("<BBB5x", 1, len(dims), 0) + struct.pack(f"<{len(dims)}Q", *dims))


def fixed(size, signed=True, be=False):
    bits0 = (0x08 if signed else 0) | (0x01 if be else 0)
    return msg(3, bytes([0x10, bits0, 0, 0]) + struct.pack("<IHH", size, 0, 8 * size))


def flt4():
    return msg(3, bytes([0x11, 0x20, 0x1F, 0]) + struct.pack("<IHHBBBBI", 4, 0, 32, 23, 8, 0, 23, 127))


def layout(addr, size, cls=1):
    return msg(8, struct.pack("<BBQQ", 3, cls, addr, size))


def make(values, n, *, det_type=None, det_dims=None, det_cls=1, evt_n=None, eof_extra=0, shift=0):
    """values: list of int16 in C order (pixels..., N). Returns file bytes."""
    det_dims = det_dims or PIX + (n,)
    det_type = det_type or fixed(2)
    evt_n = n if evt_n is None else evt_n
    names = b"\0" * 8 + b"DetAllType\0".ljust(16, b"\0") + b"EvtAllType\0".ljust(16, b"\0") + b"EngAllType\0".ljust(16, b"\0")
    ROOT, BT, HP = 96, 136, 680
    HD = HP + 32
    SN = HD + len(names)
    DET = SN + 8 + 40 * 3
    det_hdr_len = 16 + len(dspace(det_dims)) + len(det_type) + len(layout(0, 0)) + 16
    EVT = DET + det_hdr_len
    evt_hdr_len = 16 + len(dspace((evt_n,))) + len(fixed(4)) + len(layout(0, 0))
    ENG = EVT + evt_hdr_len
    eng_hdr_len = 16 + len(dspace((evt_n,))) + len(flt4()) + len(layout(0, 0))
    DATA = ENG + eng_hdr_len + shift
    det_bytes = array("h", values).tobytes() if sys.byteorder == "little" else None
    det_size = len(det_bytes)
    evt_addr = DATA + det_size
    eng_addr = evt_addr + 4 * evt_n
    eof = eng_addr + 4 * evt_n + eof_extra
    sb = b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
    sb += struct.pack("<QQII", 0, ROOT, 1, 0) + struct.pack("<QQ", BT, HP)
    buf = bytearray(eof)
    buf[0:len(sb)] = sb
    root = ohdr([msg(0x11, struct.pack("<QQ", BT, HP))])
    buf[ROOT:ROOT + len(root)] = root
    tree = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF) + struct.pack("<QQQ", 0, SN, 40)
    buf[BT:BT + len(tree)] = tree
    heap = b"HEAP" + b"\0" * 4 + struct.pack("<QQQ", len(names), UNDEF, HD)
    buf[HP:HP + 32] = heap
    buf[HD:HD + len(names)] = names
    snod = b"SNOD" + bytes([1, 0]) + struct.pack("<H", 3)
    for off, oh in ((8, DET), (24, EVT), (40, ENG)):
        snod += struct.pack("<QQII16x", off, oh, 0, 0)
    buf[SN:SN + len(snod)] = snod
    d = ohdr([dspace(det_dims), det_type, layout(DATA, det_size, det_cls), msg(0x12, struct.pack("<I4x", 0))])
    assert len(d) == det_hdr_len
    buf[DET:DET + len(d)] = d
    e = ohdr([dspace((evt_n,)), fixed(4, signed=False), layout(evt_addr, 4 * evt_n)])
    g = ohdr([dspace((evt_n,)), flt4(), layout(eng_addr, 4 * evt_n)])
    buf[EVT:EVT + len(e)] = e
    buf[ENG:ENG + len(g)] = g
    buf[DATA:DATA + det_size] = det_bytes
    buf[evt_addr:evt_addr + 4 * evt_n] = struct.pack(f"<{evt_n}I", *range(100, 100 + evt_n))
    buf[eng_addr:eng_addr + 4 * evt_n] = struct.pack(f"<{evt_n}f", *[2.5 + i for i in range(evt_n)])
    return bytes(buf)


def expect_reject(tag, data):
    try:
        parse_layout(data, pixel_shape=PIX)
    except H5Error:
        return
    raise AssertionError(f"{tag}: malformed file accepted")


def main():
    if sys.byteorder != "little":
        raise SystemExit("self-test assumes a little-endian host")
    n = 3
    # value(p, k) distinct per pixel and shot; includes the 0 and 16383 codes
    vals = []
    for p in range(NPX):
        for k in range(n):
            vals.append(0 if (p, k) == (4, 1) else 16383 if (p, k) == (7, 2) else 1000 + 11 * p + 3000 * k)
    good = make(vals, n)
    lay = parse_layout(good, pixel_shape=PIX)
    assert lay.shots == n and lay.det.shape == PIX + (n,)
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "synth.h5")
        open(path, "wb").write(good)
        lay2, a, mm, fh = cspad217.open_det(path, pixel_shape=PIX)
        ev, en, names = cspad217.aux_values(mm, lay2)
        mm.close()
        fh.close()
    assert list(ev) == [100, 101, 102] and [round(x, 3) for x in en] == [2.5, 3.5, 4.5], (ev, en)
    assert names == {"event_number": "EvtAllType", "pulse_energy": "EngAllType"}
    for k in range(n):
        want = [vals[p * n + k] for p in range(NPX)]
        got = list(cspad217.shot_of(a, n, k))
        assert got == want, f"build path shot {k}"
        addr, nn = verify_frames.locate_det(good, PIX)
        assert (addr, nn) == (lay.det.address, n)
        raw, _hi = verify_frames.derive_shot(good, addr, n, k, NPX)
        assert raw == array("h", want).tobytes(), f"verify path shot {k}"
    # data address must come from the layout message, not a constant
    shifted = make(vals, n, shift=40)
    lay_s = parse_layout(shifted, pixel_shape=PIX)
    assert lay_s.det.address == lay.det.address + 40
    a_s = array("h")
    a_s.frombytes(shifted[lay_s.det.address:lay_s.det.address + lay_s.det.nbytes])
    assert list(cspad217.shot_of(a_s, n, 1)) == [vals[p * n + 1] for p in range(NPX)]
    # rejections
    expect_reject("unsigned det", make(vals, n, det_type=fixed(2, signed=False)))
    expect_reject("big-endian det", make(vals, n, det_type=fixed(2, be=True)))
    expect_reject("chunked layout", make(vals, n, det_cls=2))
    expect_reject("wrong rank", make(vals, n, det_dims=(6, 5, n)))
    expect_reject("aux length", make(vals, n, evt_n=2))
    expect_reject("trailing bytes", make(vals, n, eof_extra=16))
    expect_reject("truncated", good[:-4])
    print("selftest ok: synthetic N=3 de-interleave (build and verify paths), offset-from-layout, 7 rejections")


if __name__ == "__main__":
    main()
