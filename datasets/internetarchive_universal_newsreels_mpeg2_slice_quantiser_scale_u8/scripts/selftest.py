#!/usr/bin/env python3
"""Synthetic self-test of both readers (mpeg2_slices.py and verify_reader.py).

Builds small MPEG-2 program streams in memory: pack headers with stuffing,
a system header, video PES packets that split the elementary stream at
arbitrary byte positions, audio PES packets whose payload deliberately
contains fake slice start codes (00 00 01 05 00, which would decode as a
quantiser_scale_code of 0 in a naive byte scan), padding packets, and an
end code. Both readers must return exactly the expected quantiser_scale
sequence, and must reject corrupted variants.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpeg2_slices as m  # noqa: E402
import verify_reader as v  # noqa: E402

NON_LINEAR = [None, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 14, 16, 18, 20, 22, 24,
              28, 32, 36, 40, 44, 48, 52, 56, 64, 72, 80, 88, 96, 104, 112]


class Bits:
    def __init__(self) -> None:
        self.v = 0
        self.n = 0

    def put(self, val: int, width: int) -> "Bits":
        self.v = (self.v << width) | (val & ((1 << width) - 1))
        self.n += width
        return self

    def bytes(self) -> bytes:
        pad = (-self.n) % 8
        return (self.v << pad).to_bytes((self.n + pad) // 8, "big")


def seq_header(w=720, h=480, aspect=2, frc=4) -> bytes:
    b = Bits().put(w, 12).put(h, 12).put(aspect, 4).put(frc, 4).put(0x3FFFF, 18).put(1, 1)
    b.put(112, 10).put(0, 1).put(0, 1).put(0, 1)  # vbv, constrained, no matrices
    return b"\x00\x00\x01\xB3" + b.bytes()


def seq_ext(prof_level=0x48, progressive=0, chroma=1) -> bytes:
    b = Bits().put(1, 4).put(prof_level, 8).put(progressive, 1).put(chroma, 2).put(0, 2).put(0, 2)
    b.put(0, 12).put(1, 1).put(0, 8).put(0, 1).put(0, 2).put(0, 5)
    return b"\x00\x00\x01\xB5" + b.bytes()


def gop() -> bytes:
    return b"\x00\x00\x01\xB8" + Bits().put(0, 25).put(1, 1).put(0, 1).put(0, 5).bytes()


def picture(tref: int, ptype: int) -> bytes:
    b = Bits().put(tref, 10).put(ptype, 3).put(0xFFFF, 16)
    if ptype in (2, 3):
        b.put(0, 1).put(7, 3)
    if ptype == 3:
        b.put(0, 1).put(7, 3)
    b.put(0, 1)
    return b"\x00\x00\x01\x00" + b.bytes()


def pic_coding_ext(qst: int, structure: int = 3) -> bytes:
    b = Bits().put(8, 4).put(0xFFFF, 16).put(0, 2).put(structure, 2).put(1, 1).put(1, 1).put(0, 1)
    b.put(qst, 1).put(0, 1).put(0, 1).put(0, 1).put(1, 1).put(0, 1).put(0, 1)
    return b"\x00\x00\x01\xB5" + b.bytes()


def slice_(row: int, code: int, rng: random.Random) -> bytes:
    # quantiser_scale_code, extra_bit_slice=0, then random macroblock-ish
    # payload with no zero bytes (so it cannot fake a start code).
    body = bytes([(code << 3) | 0b100]) + bytes(rng.randrange(1, 256) for _ in range(rng.randrange(3, 40)))
    return bytes([0, 0, 1, row]) + body


def make_es(pictures: list[tuple[int, int, list[int]]], rows: int = 30, rng=None, user_data=True) -> tuple[bytes, list[int]]:
    rng = rng or random.Random(1)
    out = [seq_header(h=rows * 16), seq_ext(), gop()]
    expected = []
    for k, (ptype, qst, codes) in enumerate(pictures):
        out.append(picture(k, ptype))
        out.append(pic_coding_ext(qst))
        if user_data:
            out.append(b"\x00\x00\x01\xB2" + b"CC data\xff")
        for r, c in enumerate(codes, 1):
            out.append(slice_(r, c, rng))
            expected.append(2 * c if qst == 0 else NON_LINEAR[c])
    out.append(b"\x00\x00\x01\xB7")
    return b"".join(out), expected


def pack_header(stuff: int) -> bytes:
    b = Bits().put(1, 2).put(0, 3).put(1, 1).put(0, 15).put(1, 1).put(0, 15).put(1, 1).put(0, 9).put(1, 1)
    b.put(25200, 22).put(3, 2).put(0x1F, 5).put(stuff, 3)
    return b"\x00\x00\x01\xBA" + b.bytes() + b"\xff" * stuff


def pes(sid: int, payload: bytes, hdr_extra: int = 5) -> bytes:
    hdr = bytes([0x81, 0x80, hdr_extra]) + b"\x21\x00\x01\x00\x01"[:hdr_extra] + b"\xff" * max(0, hdr_extra - 5)
    body = hdr + payload
    return bytes([0, 0, 1, sid]) + len(body).to_bytes(2, "big") + body


def make_ps(es: bytes, rng: random.Random, end_code: bool = True) -> bytes:
    out = [pack_header(2),
           b"\x00\x00\x01\xBB" + (6).to_bytes(2, "big") + b"\x80\xc4\xe1\x04\xe1\x7f"]
    i = 0
    while i < len(es):
        n = rng.randrange(1, 1800)
        out.append(pack_header(rng.randrange(0, 8)))
        out.append(pes(0xE0, es[i:i + n], hdr_extra=rng.choice((0, 5, 10))))
        i += n
        r = rng.random()
        if r < 0.3:  # audio with fake slice start codes inside
            out.append(pes(0xC0, b"\xff\xfd" + b"\x00\x00\x01\x05\x00" * 3 + b"\x00\x00\x01\x00\x00"))
        elif r < 0.4:
            pad = b"\xff" * rng.randrange(0, 50)
            out.append(b"\x00\x00\x01\xBE" + len(pad).to_bytes(2, "big") + pad)
    if end_code:
        out.append(b"\x00\x00\x01\xB9")
    return b"".join(out)


def both(data: bytes) -> list[int]:
    a, sta = m.decode_file(data)
    b, _ = v.extract(data)
    if bytes(a) != bytes(b):
        raise AssertionError("readers disagree")
    return list(a), sta


def expect_fail(data: bytes, what: str) -> None:
    for name, fn in (("primary", lambda d: m.decode_file(d)), ("verify", v.extract)):
        try:
            fn(data)
        except (m.FormatError, v.VerifyError):
            continue
        raise AssertionError(f"{name} reader accepted {what}")


def main() -> int:
    rng = random.Random(20261220)
    # Table check against the literal standard table.
    for c in range(1, 32):
        assert m.NON_LINEAR[c] == NON_LINEAR[c] == v.scale(c, 1), c
        assert m.LINEAR[c] == 2 * c == v.scale(c, 0), c
    pics = []
    for k in range(40):
        ptype = (1, 3, 3, 2)[k % 4]
        qst = 0 if ptype == 3 and k % 7 else 1
        pics.append((ptype, qst, [rng.randrange(1, 32) for _ in range(30)]))
    es, expected = make_es(pics, rng=rng)
    ps = make_ps(es, rng)
    got, st = both(ps)
    assert got == expected, "decoded quantiser_scale mismatch"
    assert st["pictures"] == 40 and st["slices"] == 1200, st
    assert not m.profile_problems(st), m.profile_problems(st)
    assert st["demux"]["other_pes"].get("0xC0"), "test must contain audio packets"
    # A naive byte scan over the whole PS sees the fake audio slice codes.
    naive = [ps[i + 4] >> 3 for i in range(len(ps) - 4)
             if ps[i:i + 3] == b"\x00\x00\x01" and 1 <= ps[i + 3] <= 0xAF]
    assert 0 in naive and len(naive) > len(expected)

    # Without end code is valid too.
    got2, _ = both(make_ps(es, random.Random(5), end_code=False))
    assert got2 == expected

    # Profile mismatches are reported (PAL 720x576 with 36 rows).
    pal_es, pal_exp = make_es([(1, 1, [5] * 36), (2, 1, [7] * 36)], rows=36)
    pal_es = pal_es.replace(seq_header(h=576), seq_header(h=576, frc=3))
    got3, st3 = both(make_ps(pal_es, random.Random(2)))
    assert got3 == pal_exp and m.profile_problems(st3)

    # Corruptions that must be fatal.
    zero_es, _ = make_es([(1, 1, [5] * 29 + [0])])
    expect_fail(make_ps(zero_es, random.Random(3)), "quantiser_scale_code 0")
    short_es, _ = make_es([(1, 1, [5] * 29)])
    expect_fail(make_ps(short_es, random.Random(3)), "29-slice picture")
    skip = make_es([(1, 1, [5] * 30)])[0]
    skip = skip.replace(b"\x00\x00\x01\x0d", b"\x00\x00\x01\x0e", 1)
    expect_fail(make_ps(skip, random.Random(3)), "out-of-order slice rows")
    expect_fail(ps[:-1000], "truncated program stream")
    expect_fail(ps[:5000] + b"\x12\x34" + ps[5000:], "garbage inside program stream")
    noext = es.replace(pic_coding_ext(1), b"", 1)
    expect_fail(make_ps(noext, random.Random(4)), "picture without coding extension")
    print(f"selftest ok: {len(expected)} slices, {len(ps)} byte synthetic PS, naive scan saw {len(naive)} codes incl. zeros")
    return 0


if __name__ == "__main__":
    sys.exit(main())
