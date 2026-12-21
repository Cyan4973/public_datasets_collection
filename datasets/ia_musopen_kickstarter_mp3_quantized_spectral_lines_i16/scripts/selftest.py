#!/usr/bin/env python3
"""Synthetic self-test of the Layer III spectrum decoders (mp3l3 and verify_decode).

1. Table sanity: every Huffman table is prefix-free and complete (Kraft sum 1),
   has the ISO dimensions, and a few ISO 11172-3 Table B.7 code words are
   spot-checked.
2. An independent bit-level *encoder* written here builds complete MP3 files
   (ID3v2 TSSE tag, LAME Info frame, 48 kHz 320 kbit/s joint-stereo frames)
   from random granules covering every table_select (0-31 except 4 and 14),
   long/start/short/stop blocks, mixed blocks, scfsi, both count1 tables,
   linbits escapes up to 8206, big_values 0..288, M/S toggling and a bit
   reservoir with main_data_begin up to 511 bytes and ancillary filler.
   Both decoders must return the exact is[576] of channel 0 (and mp3l3 also
   channel 1).
3. Corrupted streams (part2_3_length cut inside big_values, intensity stereo,
   table 4, wrong encoder tag, wrong Info frame count, desync, truncation)
   must be rejected.
"""
from __future__ import annotations

import random
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mp3l3  # noqa: E402
import verify_decode  # noqa: E402
from huffman_tables import BIG, QUAD_CODES, QUAD_LENGTHS, TABLE_SELECT  # noqa: E402

SFB48 = [0, 4, 8, 12, 16, 20, 24, 30, 36, 42, 50, 60, 72, 88, 106, 128, 156, 190, 230, 276, 330, 384, 576]
SLEN = [(0, 0), (0, 1), (0, 2), (0, 3), (3, 0), (1, 1), (1, 2), (1, 3),
        (2, 1), (2, 2), (2, 3), (3, 1), (3, 2), (3, 3), (4, 2), (4, 3)]
LINBITS = {16: 1, 17: 2, 18: 3, 19: 4, 20: 6, 21: 8, 22: 10, 23: 13,
           24: 4, 25: 5, 26: 6, 27: 7, 28: 8, 29: 9, 30: 11, 31: 13}
DIMS = {1: 2, 2: 3, 3: 3, 5: 4, 6: 4, 7: 6, 8: 6, 9: 6, 10: 8, 11: 8, 12: 8, 13: 16, 15: 16, 16: 16, 24: 16}
CAP = 924  # main data bytes per 960-byte frame (4 header + 32 side info)


def check_tables() -> None:
    assert sorted(BIG) == sorted(DIMS), sorted(BIG)
    for t, (dim, codes, lens) in BIG.items():
        assert dim == DIMS[t] and len(codes) == len(lens) == dim * dim, t
        assert sum(Fraction(1, 1 << l) for l in lens) == 1, f"table {t} Kraft sum != 1"
        words = sorted(format(c, f"0{l}b") for c, l in zip(codes, lens))
        assert all(not words[i + 1].startswith(words[i]) for i in range(len(words) - 1)), f"table {t} not prefix-free"
        assert all(c < (1 << l) for c, l in zip(codes, lens))
    for s in (0, 1):
        assert sum(Fraction(1, 1 << l) for l in QUAD_LENGTHS[s]) == 1
    assert TABLE_SELECT[4] is None and TABLE_SELECT[14] is None and TABLE_SELECT[0] == (0, 0)
    for t in range(16, 32):
        assert TABLE_SELECT[t] == (16 if t < 24 else 24, LINBITS[t]), t

    def word(t, x, y):
        dim, codes, lens = BIG[t]
        k = x * dim + y
        return format(codes[k], f"0{lens[k]}b")
    # ISO/IEC 11172-3 Table B.7 spot checks
    assert [word(1, 0, 0), word(1, 0, 1), word(1, 1, 0), word(1, 1, 1)] == ["1", "001", "01", "000"]
    assert word(2, 2, 2) == "000000" and word(15, 0, 0) == "111" and word(16, 15, 15) == "00000011"
    assert word(24, 0, 0) == "1111" and word(24, 15, 15) == "0011" and word(13, 15, 15) == "0000000000000001"
    assert format(QUAD_CODES[0][0], "01b") == "1" and QUAD_LENGTHS[1] == [4] * 16


class BitWriter:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def put(self, value: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            self.bits.append((value >> i) & 1)


def part2_len(g: dict, gr: int, scfsi: list[int]) -> int:
    s1, s2 = SLEN[g["scalefac_compress"]]
    if g["block_type"] == 2:
        # short: sfb 0-5 x3 windows with slen1, 6-11 x3 with slen2; mixed: 8 long + short sfb 3-11
        return (8 * s1 + 9 * s1 + 18 * s2) if g["mixed_block"] else (18 * s1 + 18 * s2)
    bands = [(0, 6, s1), (1, 5, s1), (2, 5, s2), (3, 5, s2)]
    return sum(n * s for b, n, s in bands if not (gr == 1 and scfsi[b]))


def max_abs(tsel: int) -> int:
    base, linbits = TABLE_SELECT[tsel]
    if base == 0:
        return 0
    return 15 + (1 << linbits) - 1 if linbits else DIMS[base] - 1


def rand_value(rng: random.Random, m: int) -> int:
    if m == 0:
        return 0
    r = rng.random()
    if r < 0.30:
        v = 0
    elif r < 0.75:
        v = rng.randint(1, min(m, 3))
    elif r < 0.90:
        v = rng.randint(1, m)
    else:
        v = rng.choice([m, min(m, 14), min(m, 15), min(m, 16)])
    return -v if rng.random() < 0.5 else v


def make_granule(rng: random.Random, gr: int, scfsi: list[int], scale: float, force: dict | None = None) -> tuple[dict, list[int], list[int]]:
    good = [t for t in range(32) if TABLE_SELECT[t] is not None]
    g = {"global_gain": rng.randint(0, 255), "scalefac_compress": rng.randint(0, 15),
         "preflag": rng.randint(0, 1), "scalefac_scale": rng.randint(0, 1), "count1table_select": rng.randint(0, 1)}
    if rng.random() < 0.5:
        g.update(window_switching=0, block_type=0, mixed_block=0,
                 table_select=[rng.choice(good) for _ in range(3)],
                 region0_count=rng.randint(0, 15), region1_count=rng.randint(0, 7))
    else:
        bt = rng.choice([1, 2, 2, 3])
        g.update(window_switching=1, block_type=bt, mixed_block=rng.randint(0, 1) if bt == 2 else 0,
                 table_select=[rng.choice(good), rng.choice(good), 0], subblock_gain=[rng.randint(0, 7) for _ in range(3)])
    g["big_values"] = min(288, int(rng.randint(0, 288) * scale))
    if force:
        g.update(force)
    bv2 = g["big_values"] * 2
    if g["window_switching"]:
        r1, r2 = 36, 576
    else:
        r1 = SFB48[min(g["region0_count"] + 1, 22)]
        r2 = SFB48[min(g["region0_count"] + g["region1_count"] + 2, 22)]
    r1, r2 = min(r1, bv2), min(r2, bv2)
    vals = [0] * 576
    for i in range(bv2):
        reg = 0 if i < r1 else (1 if i < r2 else 2)
        vals[i] = rand_value(rng, max_abs(g["table_select"][reg]))
    nquads = rng.randint(0, (576 - bv2) // 4)
    if force and "nquads" in force:
        nquads = force["nquads"]
    for i in range(bv2, bv2 + 4 * nquads):
        vals[i] = rng.choice([0, 0, 1, -1])
    if force and bv2 >= 2:  # pin the extreme magnitudes of the region-0 table
        m0 = max_abs(g["table_select"][0])
        vals[0], vals[1] = m0, -m0
    # encode
    w = BitWriter()
    p2 = part2_len(g, gr, scfsi)
    w.put(rng.getrandbits(p2) if p2 else 0, p2)
    for i in range(0, bv2, 2):
        reg = 0 if i < r1 else (1 if i < r2 else 2)
        base, linbits = TABLE_SELECT[g["table_select"][reg]]
        if base == 0:
            continue
        x, y = vals[i], vals[i + 1]
        ax, ay = abs(x), abs(y)
        hx, hy = (min(ax, 15), min(ay, 15)) if linbits else (ax, ay)
        dim, codes, lens = BIG[base]
        k = hx * dim + hy
        w.put(codes[k], lens[k])
        for a, h, v in ((ax, hx, x), (ay, hy, y)):
            if linbits and h == 15:
                w.put(a - 15, linbits)
            if a:
                w.put(1 if v < 0 else 0, 1)
    sel = g["count1table_select"]
    for i in range(bv2, bv2 + 4 * nquads, 4):
        q = vals[i:i + 4]
        k = sum((1 if q[j] else 0) << (3 - j) for j in range(4))
        w.put(QUAD_CODES[sel][k], QUAD_LENGTHS[sel][k])
        for v in q:
            if v:
                w.put(1 if v < 0 else 0, 1)
    # A trailing all-zero quadruple run would be ambiguous with the rzero region only if
    # it were not coded; it is coded here, so the expected vector is exactly vals.
    g["part2_3_length"] = len(w.bits)
    return g, vals, w.bits


def side_info(mdb: int, scfsi: list[list[int]], gs: list[list[dict]]) -> bytes:
    w = BitWriter()
    w.put(mdb, 9)
    w.put(0, 3)
    for ch in range(2):
        for b in range(4):
            w.put(scfsi[ch][b], 1)
    for gr in range(2):
        for ch in range(2):
            g = gs[gr][ch]
            w.put(g["part2_3_length"], 12)
            w.put(g["big_values"], 9)
            w.put(g["global_gain"], 8)
            w.put(g["scalefac_compress"], 4)
            w.put(g["window_switching"], 1)
            if g["window_switching"]:
                w.put(g["block_type"], 2)
                w.put(g["mixed_block"], 1)
                w.put(g["table_select"][0], 5)
                w.put(g["table_select"][1], 5)
                for s in g["subblock_gain"]:
                    w.put(s, 3)
            else:
                for t in g["table_select"]:
                    w.put(t, 5)
                w.put(g["region0_count"], 4)
                w.put(g["region1_count"], 3)
            w.put(g["preflag"], 1)
            w.put(g["scalefac_scale"], 1)
            w.put(g["count1table_select"], 1)
    assert len(w.bits) == 256
    return bits_to_bytes(w.bits)


def bits_to_bytes(bits: list[int]) -> bytes:
    bits = bits + [0] * (-len(bits) % 8)
    return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def header(ms: int, intensity: int = 0) -> bytes:
    h = 0xFFE00000 | (3 << 19) | (1 << 17) | (1 << 16) | (14 << 12) | (1 << 10) | (1 << 6)
    h |= ((2 if ms else 0) | intensity) << 4
    h |= 1 << 2  # original
    return h.to_bytes(4, "big")


def id3v2(tsse: str) -> bytes:
    body = b"\x00" + tsse.encode("latin-1")
    frame = b"TSSE" + len(body).to_bytes(4, "big") + b"\0\0" + body
    title = b"\x00Synthetic"
    frame += b"TIT2" + len(title).to_bytes(4, "big") + b"\0\0" + title
    frame += b"\0" * 37  # padding
    n = len(frame)
    size = bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])
    return b"ID3\x03\x00\x00" + size + frame


def info_frame(nframes: int, nbytes: int) -> bytes:
    f = bytearray(header(0) + b"\0" * 32)
    f += b"Info" + (15).to_bytes(4, "big") + nframes.to_bytes(4, "big") + nbytes.to_bytes(4, "big")
    f += bytes(range(100)) + (57).to_bytes(4, "big")
    lame = bytearray(36)
    lame[:9] = b"LAME3.99r"
    lame[9] = 0x01  # tag revision 0, vbr method 1 (CBR)
    lame[10] = 205
    f += lame
    f += b"\0" * (960 - len(f))
    return bytes(f)


def build_stream(seed: int, nframes: int, tsse: str = "LAME 32bits version 3.99.5 (http://lame.sf.net)",
                 intensity_frame: int = -1, force: dict | None = None):
    rng = random.Random(seed)
    stream_bits: list[int] = []   # concatenated main data of all audio frames
    frames_si, expected = [], [[], []]
    prev_end_byte = 0
    for k in range(nframes):
        lo = max(prev_end_byte, k * CAP - rng.randint(0, 511))
        budget_bits = ((k + 1) * CAP - lo) * 8
        scale = 1.0
        while True:
            scfsi = [[rng.randint(0, 1) for _ in range(4)] for _ in range(2)]
            gs, vs, bs = [[None, None], [None, None]], [[None, None], [None, None]], []
            for gr in range(2):
                for ch in range(2):
                    gs[gr][ch], vs[gr][ch], bits = make_granule(rng, gr, scfsi[ch], scale, force if (k == 1 and gr == 0 and ch == 0) else None)
                    bs.extend(bits)
            if len(bs) <= budget_bits and all(g["part2_3_length"] < 4096 for row in gs for g in row):
                break
            scale *= 0.7
        while len(stream_bits) < lo * 8:   # ancillary filler up to this frame's start
            stream_bits.append(rng.getrandbits(1))
        stream_bits.extend(bs)
        prev_end_byte = (len(stream_bits) + 7) // 8
        frames_si.append((k * CAP - lo, scfsi, gs, rng.randint(0, 1)))
        for gr in range(2):
            for ch in range(2):
                expected[ch].extend(vs[gr][ch])
    while len(stream_bits) < nframes * CAP * 8:
        stream_bits.append(rng.getrandbits(1))
    main = bits_to_bytes(stream_bits)
    out = bytearray()
    for k, (mdb, scfsi, gs, ms) in enumerate(frames_si):
        out += header(ms, 1 if k == intensity_frame else 0) + side_info(mdb, scfsi, gs) + main[k * CAP:(k + 1) * CAP]
    audio = info_frame(nframes, 960 * (nframes + 1)) + bytes(out)
    return id3v2(tsse) + audio + b"TAG" + b"\0" * 125, expected, frames_si


def expect_error(label: str, data: bytes) -> None:
    for name, fn in (("mp3l3", lambda d: mp3l3.decode_file(d)), ("verify_decode", lambda d: verify_decode.decode_ch0(d))):
        try:
            fn(data)
        except (mp3l3.Mp3FormatError, verify_decode.DecodeError):
            continue
        raise AssertionError(f"{name} accepted corrupted stream: {label}")


def main() -> int:
    check_tables()
    total = 0
    for seed in (1, 2, 3):
        data, expected, frames = build_stream(seed, 60)
        r0 = mp3l3.decode_file(data, 0)
        r1 = mp3l3.decode_file(data, 1)
        v = verify_decode.decode_ch0(data)
        assert list(r0["values"]) == expected[0], f"mp3l3 ch0 mismatch (seed {seed})"
        assert list(r1["values"]) == expected[1], f"mp3l3 ch1 mismatch (seed {seed})"
        assert list(v) == expected[0], f"verify_decode ch0 mismatch (seed {seed})"
        st = r0["stats"]
        assert st["granule_channels_checked"] == 240 and st["audio_frames"] == 60
        assert st["block_type"][2] > 0 and st["block_type"][0] > 0 and st["mixed_blocks"] > 0
        assert max(mdb for mdb, _, _, _ in frames) > 300
        total += len(expected[0])
    # coverage of extreme values: every escape table at its maximum magnitude
    for t in range(16, 32):
        data, expected, _ = build_stream(100 + t, 3, force={"window_switching": 0, "block_type": 0, "mixed_block": 0,
                                                             "table_select": [t, t, t], "region0_count": 15,
                                                             "region1_count": 7, "big_values": 40, "nquads": 3})
        assert list(mp3l3.decode_file(data)["values"]) == expected[0]
        assert list(verify_decode.decode_ch0(data)) == expected[0]
    data, expected, _ = build_stream(7, 3, force={"window_switching": 0, "block_type": 0, "mixed_block": 0,
                                                   "table_select": [23, 31, 23], "region0_count": 3, "region1_count": 2,
                                                   "big_values": 2, "nquads": 0})
    assert list(mp3l3.decode_file(data)["values"]) == expected[0] and max(expected[0]) == mp3l3.MAX_ABS
    assert list(verify_decode.decode_ch0(data)) == expected[0]
    # Negative tests
    good, _, frames = build_stream(11, 8)
    audio_start = good.index(b"\xff\xfb")
    first_audio = audio_start + 960
    expect_error("wrong TSSE", build_stream(11, 8, tsse="LAME 3.100")[0])
    expect_error("intensity stereo", build_stream(11, 8, intensity_frame=3)[0])
    expect_error("truncated file", good[:-128 - 500])
    bad = bytearray(good)
    bad[first_audio + 3 * 960] ^= 0x01  # break the sync of the 4th audio frame
    expect_error("desync", bytes(bad))
    bad = bytearray(good)
    bad[audio_start + 4 + 32 + 8 + 3] ^= 0x01  # Info frame count
    expect_error("Info frame count", bytes(bad))
    # table_select 4 in gr0/ch0 of the first audio frame (long block): patch side info bits
    for fr in range(8):
        mdb, scfsi, gs, ms = frames[fr]
        g = gs[0][0]
        if not g["window_switching"] and g["big_values"] > 0:
            bad = bytearray(good)
            off = first_audio + fr * 960 + 4
            si = int.from_bytes(bad[off:off + 32], "big")
            pos = 256 - (9 + 3 + 8 + 12 + 9 + 8 + 4 + 1)  # start of table_select[0] of gr0/ch0
            si = (si & ~(31 << (pos - 5))) | (4 << (pos - 5))
            bad[off:off + 32] = si.to_bytes(32, "big")
            expect_error("table_select 4", bytes(bad))
            break
    else:
        raise AssertionError("no long-block granule to patch")
    # part2_3_length cut inside the big_values region
    for fr in range(8):
        mdb, scfsi, gs, ms = frames[fr]
        g = gs[0][0]
        if g["big_values"] > 40 and any(TABLE_SELECT[t] and TABLE_SELECT[t][0] for t in g["table_select"]):
            bad = bytearray(good)
            off = first_audio + fr * 960 + 4
            si = int.from_bytes(bad[off:off + 32], "big")
            pos = 256 - (9 + 3 + 8)  # part2_3_length of gr0/ch0
            short = max(0, g["part2_3_length"] // 4)
            si = (si & ~(0xFFF << (pos - 12))) | (short << (pos - 12))
            bad[off:off + 32] = si.to_bytes(32, "big")
            expect_error("part2_3_length cut", bytes(bad))
            break
    else:
        raise AssertionError("no granule to cut")
    print(f"selftest ok: {total} synthetic channel-0 lines round-tripped exactly by both decoders; "
          f"escape tables 16-31 at max magnitude; 7 corruption classes rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
