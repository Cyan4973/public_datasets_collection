#!/usr/bin/env python3
"""Synthetic-bitstream self-test for mp3sf.py (build) and verify_parse.py (verify).

A tiny MPEG-1 Layer III *writer* builds a stream with: an ID3v2.4 tag, a
LAME-style Xing frame, audio frames at several bitrates (with padding),
main data spread over the bit reservoir (main_data_begin > 0, stuffing
gaps), one leading frame with an incomplete reservoir, all 16
scalefac_compress values, SCFSI reuse in granule 1, normal/start/stop/short/
mixed blocks, random 'Huffman' filler after part2, and trailing APE + ID3v1
tags. Both parsers must return exactly the expected effective scalefactor
bytes; malformed variants must be rejected.
"""
from __future__ import annotations

import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mp3sf  # noqa: E402
import verify_parse  # noqa: E402

SLEN = mp3sf.SLEN
BR_INDEX = {32: 1, 64: 5, 128: 9, 192: 11, 256: 13, 320: 14}


class BW:
    def __init__(self):
        self.bits: list[str] = []

    def w(self, v: int, n: int):
        if n:
            assert 0 <= v < (1 << n), (v, n)
            self.bits.append(format(v, f"0{n}b"))

    def text(self) -> str:
        return "".join(self.bits)


def to_bytes(bits: str) -> bytes:
    pad = (-len(bits)) % 8
    bits += "0" * pad
    return int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""


def header(kbps: int, padding: int) -> bytes:
    h = (0x7FF << 21) | (3 << 19) | (1 << 17) | (1 << 16)  # MPEG-1, Layer III, no CRC
    h |= BR_INDEX[kbps] << 12 | (1 << 10) | (padding << 9) | (1 << 6)  # 48 kHz, joint stereo
    return struct.pack(">I", h)


def side_info(mdb: int, scfsi, gr) -> bytes:
    b = BW()
    b.w(mdb, 9)
    b.w(0, 3)
    for c in range(2):
        for k in range(4):
            b.w(scfsi[c][k], 1)
    for g in range(2):
        for c in range(2):
            d = gr[g][c]
            b.w(d["p23"], 12)
            b.w(0, 9)
            b.w(150, 8)
            b.w(d["sc"], 4)
            if d["bt"] == 0:
                b.w(0, 1)
                b.w(0, 15)
                b.w(0, 7)
            else:
                b.w(1, 1)
                b.w(d["bt"], 2)
                b.w(d["mixed"], 1)
                b.w(0, 10)
                b.w(0, 9)
            b.w(d.get("preflag", 0), 1)
            b.w(d.get("sfs", 0), 1)
            b.w(1, 1)  # count1table_select set, to pin the scalefac_scale bit position
    bits = b.text()
    assert len(bits) == 256
    return to_bytes(bits)


def make_stream(rng: random.Random, n_frames: int = 60, scfsi_violation: bool = False,
                part2_overflow: bool = False) -> tuple[bytes, bytes, dict]:
    expected = bytearray()
    frames = []  # (kbps, padding, side-info dict, granule bitstrings)
    sc_cycle = list(range(16))
    n_kinds = {"short": 0, "mixed": 0, "long": 0, "sfs": 0, "skipped_frames": 0}
    for fi in range(n_frames):
        kbps = rng.choice([128, 192, 256, 320])
        padding = rng.randint(0, 1)
        scfsi = [[0] * 4, [0] * 4]
        gr = [[None, None], [None, None]]
        gbits = []
        g0_long = [None, None]
        emit = fi != 0  # frame 0 has an incomplete reservoir and is skipped
        for g in range(2):
            for c in range(2):
                sc = sc_cycle[(fi * 4 + g * 2 + c) % 16]
                s1, s2 = SLEN[sc]
                r = rng.random()
                if fi % 7 == 3 and g == 0 and c == 1:
                    bt, mixed = 2, 0
                elif fi % 11 == 5 and c == 0:
                    bt, mixed = 2, 1
                elif r < 0.1:
                    bt, mixed = 1, 0
                elif r < 0.2:
                    bt, mixed = 3, 0
                else:
                    bt, mixed = 0, 0
                bw = BW()
                sfs = 1 if (bt != 2 and rng.random() < 0.08) else 0
                if bt == 2:
                    count1 = 17 if mixed else 18
                    for _ in range(count1):
                        bw.w(rng.randrange(1 << s1) if s1 else 0, s1)
                    for _ in range(18):
                        bw.w(rng.randrange(1 << s2) if s2 else 0, s2)
                    if emit:
                        n_kinds["mixed" if mixed else "short"] += 1
                else:
                    reuse = [0] * 4
                    if g == 1 and g0_long[c] is not None:
                        reuse = [rng.randint(0, 1) for _ in range(4)]
                        scfsi[c] = reuse
                    elif g == 1 and scfsi_violation and fi == 10:
                        scfsi[c] = [1, 0, 0, 0]
                        reuse = [1, 0, 0, 0]
                    vec = [0] * 21
                    for gi, (a, z) in enumerate(mp3sf.SCFSI_GROUPS):
                        n = s1 if a < 11 else s2
                        for k in range(a, z):
                            if g == 1 and reuse[gi]:
                                vec[k] = g0_long[c][k] if g0_long[c] is not None else 0
                            else:
                                vec[k] = rng.randrange(1 << n) if n else 0
                                bw.w(vec[k], n)
                    if g == 0:
                        g0_long[c] = vec
                    if emit and sfs:
                        n_kinds["sfs"] += 1
                    elif emit:
                        expected += bytes(vec)
                        n_kinds["long"] += 1
                if bt == 2 and g == 0:
                    g0_long[c] = None
                part2 = len(bw.text())
                filler = rng.randint(0, 600)
                for _ in range(filler):
                    bw.w(rng.randint(0, 1), 1)
                p23 = part2 + filler
                if part2_overflow and fi == 12 and g == 1 and c == 1 and part2 > 0:
                    p23 = part2 - 1
                gr[g][c] = {"p23": p23, "sc": sc, "bt": bt, "mixed": mixed, "preflag": rng.randint(0, 1), "sfs": sfs}
                gbits.append(bw.text())
        # scfsi of granule 1 may only refer to long granule-0 data (already ensured)
        frames.append((kbps, padding, scfsi, gr, gbits))
    n_kinds["skipped_frames"] = 1

    # Lay out main data in the reservoir.
    caps = [144 * kb * 1000 // 48000 + pd - 4 - 32 for kb, pd, *_ in frames]
    total = sum(caps)
    md = ["0"] * (total * 8)
    mdbs = []
    R = 0
    prev_end = 0
    for i, (kb, pd, scfsi, gr, gbits) in enumerate(frames):
        payload = "".join(gbits)
        if i == 0:
            mdbs.append(7)  # points before the reservoir start: incomplete, skipped
            prev_end = 0
            R += caps[i]
            continue
        start = max(prev_end, R - rng.randint(0, 300))
        start = max(start, R - 511)
        need = (len(payload) + 7) // 8
        if start + need > R + caps[i]:
            raise AssertionError("synthetic frame payload does not fit")
        md[start * 8:start * 8 + len(payload)] = list(payload)
        mdbs.append(R - start)
        prev_end = start + need
        R += caps[i]
    mdbytes = to_bytes("".join(md))
    assert len(mdbytes) == total

    audio = bytearray()
    off = 0
    for i, (kb, pd, scfsi, gr, gbits) in enumerate(frames):
        audio += header(kb, pd) + side_info(mdbs[i], scfsi, gr) + mdbytes[off:off + caps[i]]
        off += caps[i]
    # Xing frame (128 kbps, no padding: 384 bytes)
    xlen = 384
    xing = bytearray(header(128, 0) + bytes(32))
    xing += b"Xing" + struct.pack(">III", 15, n_frames, xlen + len(audio)) + bytes(100) + struct.pack(">I", 0)
    xing += b"LAME3.99r" + bytes([0x04])
    xing += bytes(xlen - len(xing))
    body = bytes(xing) + bytes(audio)
    tagbody = b"\x00" * 300
    sz = len(tagbody)
    id3 = b"ID3\x04\x00\x00" + bytes([(sz >> 21) & 0x7F, (sz >> 14) & 0x7F, (sz >> 7) & 0x7F, sz & 0x7F]) + tagbody
    ape_items = b"APE-ITEMS-PAYLOAD"
    ape_footer = b"APETAGEX" + struct.pack("<IIII", 2000, len(ape_items) + 32, 1, 0) + bytes(8)
    id3v1 = b"TAG" + bytes(125)
    data = id3 + body + ape_items + ape_footer + id3v1
    return data, bytes(expected), n_kinds


def main() -> None:
    rng = random.Random(20261222)
    for trial in range(4):
        data, expected, kinds = make_stream(rng)
        a, st = mp3sf.extract(data)
        v, vst = verify_parse.reextract(data)
        assert a == expected, f"build parser mismatch in trial {trial}"
        assert v == expected, f"verify parser mismatch in trial {trial}"
        assert st["frames"] == st["xing_frames"] == 60, st
        assert st["xing_bytes"] == st["stream_bytes"], st
        assert st["frames_skipped_incomplete_reservoir"] == 1 and vst["skipped_frames"] == 1, (st, vst)
        assert st["dropped_short"] == kinds["short"] and st["dropped_mixed"] == kinds["mixed"], (st, kinds)
        assert st["emitted_granule_channels"] * 21 == len(expected)
        assert st["stripped_tags"] == ["id3v1", "ape"], st["stripped_tags"]
        assert vst["dropped_short_or_mixed"] == kinds["short"] + kinds["mixed"]
        assert kinds["sfs"] > 0 and st["dropped_scalefac_scale"] == vst["dropped_scalefac_scale"] == kinds["sfs"], (st, vst, kinds)
    # malformed variants must be rejected by both parsers
    for kw in ({"scfsi_violation": True}, {"part2_overflow": True}):
        data, _, _ = make_stream(random.Random(7), **kw)
        for name, fn, exc in (("build", mp3sf.extract, mp3sf.Mp3FormatError),
                              ("verify", verify_parse.reextract, verify_parse.VerifyError)):
            try:
                fn(data)
            except exc:
                continue
            raise AssertionError(f"{name} parser accepted malformed stream {kw}")
    data, _, _ = make_stream(random.Random(8))
    bad = bytearray(data)
    bad[310 + 384 + 1] ^= 0x02  # flip the layer bits of the first audio frame header
    for fn, exc in ((mp3sf.extract, mp3sf.Mp3FormatError), (verify_parse.reextract, verify_parse.VerifyError)):
        try:
            fn(bytes(bad))
        except exc:
            continue
        raise AssertionError("corrupted header accepted")
    print("selftest=ok (synthetic MPEG-1 Layer III scalefactor streams: 4 exact incl. scalefac_scale drops, 3 malformed rejected)")


if __name__ == "__main__":
    main()
