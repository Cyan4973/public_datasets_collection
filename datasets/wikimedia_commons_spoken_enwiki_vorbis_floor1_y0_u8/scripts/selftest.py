"""Synthetic self-test of both readers (build: vorbis_floor1, verify: verify_reader).

Builds Ogg Vorbis streams from scratch with an LSB-first bit writer: setup
headers exercising codebook lookup types 0/1/2 (including lookup1 boundary
cases such as 1000 entries x 3 dims), ordered, sparse and dense length lists,
floor0 and floor1 (subclasses 0..3, multipliers 1..4), residues 0/1/2 with
cascade high bits, mappings with/without submaps and coupling, and modes with
short/long blocks (window flags). Audio packets carry known Y[0] values or the
floor-unused flag; packets span pages, include exact multiples of 255 bytes and
multi-page packets. Pages carry CRCs from an independent table-driven CRC.
Then checks a set of corruptions that must raise.
"""

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_reader as vr  # noqa: E402
import vorbis_floor1 as vf  # noqa: E402

# ------------------------------------------------------------ reference CRC
_T = []
for i in range(256):
    r = i << 24
    for _ in range(8):
        r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else (r << 1)
    _T.append(r & 0xFFFFFFFF)


def ref_crc(b):
    c = 0
    for x in b:
        c = ((c << 8) & 0xFFFFFFFF) ^ _T[((c >> 24) ^ x) & 0xFF]
    return c


class BW:
    def __init__(self):
        self.bits = []

    def w(self, val, n):
        assert 0 <= val < (1 << n) or n == 0, (val, n)
        for i in range(n):
            self.bits.append((val >> i) & 1)

    def bytes(self):
        out = bytearray((len(self.bits) + 7) // 8)
        for i, b in enumerate(self.bits):
            out[i >> 3] |= b << (i & 7)
        return bytes(out)


def ident(channels, rate):
    return (b"\x01vorbis" + struct.pack("<IBIiiiB", 0, channels, rate, 0, 64000, 0, (11 << 4) | 8) + b"\x01")


def comment(vendor):
    v = vendor.encode()
    return b"\x03vorbis" + struct.pack("<I", len(v)) + v + struct.pack("<I", 1) + struct.pack("<I", 5) + b"A=bcd" + b"\x01"


def codebook(w, dims, entries, mode, lookup, rnd):
    w.w(0x564342, 24); w.w(dims, 16); w.w(entries, 24)
    if mode == "ordered":
        w.w(1, 1)
        w.w(rnd.randrange(8), 5)
        cur = 0
        while cur < entries:
            num = rnd.randint(0, entries - cur) if rnd.random() < 0.7 else entries - cur
            w.w(num, vf.ilog(entries - cur))
            cur += num
    elif mode == "sparse":
        w.w(0, 1); w.w(1, 1)
        for _ in range(entries):
            used = rnd.random() < 0.6
            w.w(int(used), 1)
            if used:
                w.w(rnd.randrange(32), 5)
    else:
        w.w(0, 1); w.w(0, 1)
        for _ in range(entries):
            w.w(rnd.randrange(32), 5)
    w.w(lookup, 4)
    if lookup:
        w.w(rnd.getrandbits(32), 32); w.w(rnd.getrandbits(32), 32)
        vb = rnd.randint(1, 16)
        w.w(vb - 1, 4); w.w(rnd.randrange(2), 1)
        n = vf.lookup1_values(entries, dims) if lookup == 1 else entries * dims
        for _ in range(n):
            w.w(rnd.randrange(1 << vb), vb)


BOOKS = [  # dims, entries, length mode, lookup type
    (1, 8, "dense", 0), (2, 10, "sparse", 1), (4, 20, "ordered", 2), (3, 1000, "ordered", 1),
    (2, 17, "dense", 1), (2, 16, "sparse", 1), (4, 81, "ordered", 1), (8, 256, "dense", 1),
    (1, 3, "ordered", 2), (5, 243, "sparse", 1), (2, 1, "dense", 0), (3, 125, "dense", 1),
]


def setup(channels, ch0_mults, rnd, ch0_floor0=False):
    """ch0_mults: multiplier of channel 0's floor for mode 0,1,2."""
    w = BW()
    w.w(len(BOOKS) - 1, 8)
    for b in BOOKS:
        codebook(w, *b, rnd)
    w.w(1, 6); w.w(0, 16); w.w(0, 16)  # two time placeholders
    floors = [("f0",), ("f1", 2, 0), ("f1", ch0_mults[0], 1), ("f1", ch0_mults[1], 2), ("f1", ch0_mults[2], 3)]
    w.w(len(floors) - 1, 6)
    for f in floors:
        if f[0] == "f0":
            w.w(0, 16); w.w(30, 8); w.w(44100 // 2, 16); w.w(256, 16); w.w(20, 6); w.w(100, 8)
            w.w(2, 4); w.w(0, 8); w.w(3, 8); w.w(5, 8)
        else:
            w.w(1, 16)
            nparts = rnd.randint(1, 31)
            pcl = [rnd.randrange(4) for _ in range(nparts)]
            pcl[0] = 3
            w.w(nparts, 5)
            for c in pcl:
                w.w(c, 4)
            cd = []
            for c in range(4):
                d = rnd.randint(1, 2) if f[2] else 1
                cd.append(d)
                sub = (c + f[2]) % 4
                w.w(d - 1, 3); w.w(sub, 2)
                if sub:
                    w.w(rnd.randrange(len(BOOKS)), 8)
                for _ in range(1 << sub):
                    w.w(rnd.randrange(len(BOOKS) + 1), 8)
            while 2 + sum(cd[c] for c in pcl) > 65:
                raise AssertionError("bad synthetic floor")
            rb = rnd.randint(4, 10)
            w.w(f[1] - 1, 2); w.w(rb, 4)
            for c in pcl:
                for _ in range(cd[c]):
                    w.w(rnd.randrange(1 << rb), rb)
    w.w(2, 6)  # three residues
    for rtype in (0, 1, 2):
        w.w(rtype, 16); w.w(0, 24); w.w(rnd.randrange(1 << 20), 24); w.w(31, 24)
        ncls = rnd.randint(1, 10)
        w.w(ncls - 1, 6); w.w(rnd.randrange(len(BOOKS)), 8)
        casc = []
        for i in range(ncls):
            c = rnd.randrange(256) if i else 0xFF
            casc.append(c)
            w.w(c & 7, 3)
            if c >> 3:
                w.w(1, 1); w.w(c >> 3, 5)
            else:
                w.w(0, 1)
        for c in casc:
            for j in range(8):
                if c & (1 << j):
                    w.w(rnd.randrange(len(BOOKS)), 8)
    cb = vf.ilog(channels - 1)
    # mapping 0: single submap -> floor (0 if ch0_floor0 else 2)
    # mapping 1: 2 submaps, mux[0]=1 -> floor 3, coupling if stereo
    # mapping 2: 3 submaps, mux[0]=2 -> floor 4
    w.w(2, 6)
    w.w(0, 16); w.w(0, 1); w.w(0, 1); w.w(0, 2)
    w.w(0, 8); w.w(0 if ch0_floor0 else 2, 8); w.w(0, 8)
    w.w(0, 16); w.w(1, 1); w.w(1, 4)
    if channels > 1:
        w.w(1, 1); w.w(0, 8); w.w(0, cb); w.w(1, cb)
    else:
        w.w(0, 1)
    w.w(0, 2)
    for ch in range(channels):
        w.w(1 if ch == 0 else 0, 4)
    for f in (1, 3):
        w.w(0, 8); w.w(f, 8); w.w(1, 8)
    w.w(0, 16); w.w(1, 1); w.w(2, 4); w.w(0, 1); w.w(0, 2)
    for ch in range(channels):
        w.w(2 if ch == 0 else ch % 2, 4)
    for f in (1, 1, 4):
        w.w(0, 8); w.w(f, 8); w.w(2, 8)
    w.w(2, 6)  # three modes: short/map0, long/map1, long/map2
    for bf, m in ((0, 0), (1, 1), (1, 2)):
        w.w(bf, 1); w.w(0, 16); w.w(0, 16); w.w(m, 8)
    w.w(1, 1)
    return b"\x05vorbis" + w.bytes()


def audio(mode, mults, rnd, length_hint):
    w = BW()
    w.w(0, 1); w.w(mode, 2)
    if mode:
        w.w(rnd.randrange(2), 1); w.w(rnd.randrange(2), 1)
    mult = mults[mode]
    if rnd.random() < 0.15:
        w.w(0, 1)
        y = 255
    else:
        w.w(1, 1)
        rng = vf.FLOOR1_RANGE[mult - 1]
        y = rnd.randrange(rng)
        bits = vf.ilog(rng - 1)
        w.w(y, bits); w.w(rnd.randrange(rng), bits)
    b = w.bytes()
    b += bytes(rnd.randrange(256) for _ in range(max(0, length_hint - len(b))))
    return b, y


def mux(packets, rnd, serial=0x1234):
    """Ogg pages; header packet 0 alone on page 0, then random page breaks."""
    pages = []
    segs = []  # list of (lacing values, data) for current page
    seq = 0
    cont = False
    first = True

    def flush(eos=False):
        nonlocal seq, cont, segs, first
        lac = bytes(x for x, _ in segs)
        body = b"".join(d for _, d in segs)
        flags = (1 if cont else 0) | (2 if first else 0) | (4 if eos else 0)
        hdr = b"OggS" + bytes([0, flags]) + struct.pack("<qIII", 0, serial, seq, 0) + bytes([len(lac)]) + lac
        page = bytearray(hdr + body)
        page[22:26] = struct.pack("<I", ref_crc(bytes(page)))
        pages.append(bytes(page))
        cont = bool(segs) and segs[-1][0] == 255
        seq += 1
        segs = []
        first = False

    for i, pk in enumerate(packets):
        pos = 0
        while True:
            take = min(255, len(pk) - pos)
            segs.append((take, pk[pos:pos + take]))
            pos += take
            if len(segs) >= rnd.choice((7, 30, 255)):
                flush()
            if take < 255:
                break
        if i == 0:
            flush()
    flush(eos=True) if segs else None
    if not segs and pages:
        # mark last page EOS
        last = bytearray(pages[-1])
        last[5] |= 4
        last[22:26] = b"\0\0\0\0"
        last[22:26] = struct.pack("<I", ref_crc(bytes(last)))
        pages[-1] = bytes(last)
    return b"".join(pages)


def make_stream(seed, channels, mults, npk=3000, ch0_floor0=False):
    rnd = random.Random(seed)
    pks = [ident(channels, 44100), comment("Xiph.Org libVorbis I 20200704 (Reducing Environment)"),
           setup(channels, mults, rnd, ch0_floor0)]
    exp = bytearray()
    for i in range(npk):
        lh = rnd.choice((1, 2, 3, 40, 254, 255, 256, 510, 600, 765, 1200, 3000))
        pk, y = audio(rnd.randrange(3), mults, rnd, lh)
        pks.append(pk)
        exp.append(y)
    return mux(pks, rnd), bytes(exp)


def expect_fail(label, fn):
    try:
        fn()
    except (vf.VorbisError, vr.ReaderError):
        return
    raise AssertionError(f"corruption not detected: {label}")


def main():
    # CRC implementation cross-check.
    rnd = random.Random(7)
    for n in (0, 1, 5, 27, 300, 4096):
        b = bytes(rnd.randrange(256) for _ in range(n))
        assert vf.ogg_crc(b) == ref_crc(b), n
    # lookup1 boundaries.
    for e, d in ((1000, 3), (999, 3), (1001, 3), (81, 4), (80, 4), (256, 8), (1, 5), (243, 5), (17, 2), (16, 2)):
        k = 0
        while (k + 1) ** d <= e:
            k += 1
        assert vf.lookup1_values(e, d) == k, (e, d)
    cases = 0
    for seed, ch, mults in ((1, 1, (2, 2, 2)), (2, 2, (2, 2, 2)), (3, 1, (1, 3, 4)), (4, 2, (4, 1, 2)), (5, 6, (2, 3, 2))):
        data, exp = make_stream(seed, ch, mults)
        info, got, st = vf.extract_y0(data)
        assert got == exp, f"build reader mismatch seed={seed}"
        assert st["short_blocks"] + st["long_blocks"] == len(exp)
        assert info["channels"] == ch and info["rate"] == 44100
        c2, r2, vend, got2 = vr.read_file(data)
        assert got2 == exp, f"verify reader mismatch seed={seed}"
        assert (c2, r2) == (ch, 44100) and vend.startswith("Xiph.Org libVorbis I")
        cases += 1
        # truncated prefix: header probe must still work
        pinfo, _ = vf.parse_headers(data[:5000], allow_truncated=True)
        assert pinfo["channels"] == ch
    data, exp = make_stream(11, 1, (2, 2, 2), npk=400)
    # corruptions
    bad = bytearray(data); bad[100] ^= 1
    expect_fail("crc", lambda: vf.extract_y0(bytes(bad)))
    expect_fail("truncated", lambda: vf.extract_y0(data[:-10]))
    expect_fail("truncated-v", lambda: vr.read_file(data[:-10]))
    expect_fail("trailing", lambda: vf.extract_y0(data + b"x"))
    expect_fail("trailing-v", lambda: vr.read_file(data + b"OggS"))
    noeos = bytearray(data)
    # find last page start and clear EOS (fix CRC so only the flag is wrong)
    last = noeos.rfind(b"OggS")
    noeos[last + 5] &= ~4
    noeos[last + 22:last + 26] = b"\0\0\0\0"
    noeos[last + 22:last + 26] = struct.pack("<I", ref_crc(bytes(noeos[last:])))
    expect_fail("no-eos", lambda: vf.extract_y0(bytes(noeos)))
    expect_fail("no-eos-v", lambda: vr.read_file(bytes(noeos)))
    # floor0 on channel 0
    d0, _ = make_stream(12, 1, (2, 2, 2), npk=50, ch0_floor0=True)
    expect_fail("floor0", lambda: vf.extract_y0(d0))
    expect_fail("floor0-v", lambda: vr.read_file(d0))
    # broken setup: flip codebook sync, rebuild pages
    rnd = random.Random(13)
    st = bytearray(setup(1, (2, 2, 2), rnd)); st[8] ^= 0x10
    pk = [ident(1, 44100), comment("x"), bytes(st), b"\x00\x01"]
    expect_fail("sync", lambda: vf.extract_y0(mux(pk, random.Random(1))))
    expect_fail("sync-v", lambda: vr.read_file(mux(pk, random.Random(1))))
    st = setup(1, (2, 2, 2), random.Random(14)) + b"\x00"
    pk = [ident(1, 44100), comment("x"), st, b"\x00\x01"]
    expect_fail("setup-trailing", lambda: vf.extract_y0(mux(pk, random.Random(1))))
    expect_fail("setup-trailing-v", lambda: vr.read_file(mux(pk, random.Random(1))))
    # header packet in audio section
    st = setup(1, (2, 2, 2), random.Random(15))
    pk = [ident(1, 44100), comment("x"), st, b"\x01junk"]
    expect_fail("audio-type", lambda: vf.extract_y0(mux(pk, random.Random(1))))
    expect_fail("audio-type-v", lambda: vr.read_file(mux(pk, random.Random(1))))
    print(f"selftest ok: {cases} synthetic streams match both readers; corruption checks raised")


if __name__ == "__main__":
    main()
