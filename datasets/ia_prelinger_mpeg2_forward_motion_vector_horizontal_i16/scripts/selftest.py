#!/usr/bin/env python3
"""Synthetic self-test of mpeg2_mv.py (run by build.sh and verify.sh).

1. VLC tables: prefix-free (checked at import), and the exact Kraft sums of
   Tables B.1, B.9, B.10, B.12-B.15 (an error in any transcribed code word
   changes these sums or breaks prefix-freeness).
2. An independent encoder model writes random MPEG-2 program streams in the
   pinned profile: I, P and B frame pictures, frame_pred_frame_dct 0 and 1,
   intra_vlc_format 0 and 1, concealment vectors, every macroblock_type,
   skipped macroblocks, quantiser updates, dct_type, frame / field /
   dual-prime motion, motion_code + residual with wrap-around, all 64 coded
   block patterns, DCT coefficients from both tables including escapes and
   the non-intra first-coefficient rule, intra_slice extension bits, several
   slices per row, audio packets interleaved. The encoder keeps its own PMV
   state (prediction, wrap, resets of 7.6.3.4) and records the forward
   frame-motion horizontal vectors it intends; the decoder must return
   exactly that list, and so must the independent reader verify_reader.py.
3. Corruption: a truncated stream must raise FormatError, and most single-byte
   deletions inside slice data must too (a deletion inside DCT coefficient
   data may resynchronise within the block and stay valid).
"""
from __future__ import annotations

import random
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpeg2_mv as m  # noqa: E402
import verify_reader  # noqa: E402


def kraft(codes) -> Fraction:
    return sum((Fraction(1, 2 ** len(c)) for c in codes), Fraction(0))


def check_tables() -> None:
    b14 = [c for _, _, c in m.B14] + [m.B14_RUN0_LEVEL1, m.B14_EOB, m.DCT_ESCAPE]
    b15 = [c for _, _, c in m.B15] + [m.B15_EOB, m.DCT_ESCAPE]
    assert len(m.B14) == 110 and len(m.B15) == 111
    # B.14 is complete except the 12-zero prefix reserved for start codes.
    assert kraft(b14) == 1 - Fraction(1, 2 ** 12), kraft(b14)
    # B.15 additionally leaves unused the B.14 code words of the entries it
    # moves to shorter codes: (0,8)..(0,11), (1,5), (2,4) [12-bit] and
    # (0,12)..(0,15) [13-bit].
    assert kraft(b15) == 1 - Fraction(1, 2 ** 12) - Fraction(6, 2 ** 12) - Fraction(4, 2 ** 13), kraft(b15)
    # Table B.9 complete except '000000000'.
    assert kraft(m.CBP_CODES) == 1 - Fraction(1, 512) and sorted(m.CBP_CODES.values()) == list(range(64))
    # Table B.10 with sign bits: '0000000x...' and '00000010' unused.
    mc = []
    for c, v in m.MOTION_CODES.items():
        mc += [c] if v == 0 else [c + "0", c + "1"]
    assert kraft(mc) == Fraction(2024, 2048), kraft(mc)
    # Table B.1 + macroblock_escape: 1024+512+256+128+32+48+12+12+1 (MPEG-1 stuffing code removed).
    assert kraft(list(m.ADDR_CODES) + [m.ADDR_ESCAPE]) == Fraction(2025, 2048)
    assert kraft(m.DC_LUMA_CODES) == 1 and kraft(m.DC_CHROMA_CODES) == 1
    assert kraft(m.MBTYPE_CODES[m.I_PIC]) == Fraction(3, 4)
    assert kraft(m.MBTYPE_CODES[m.P_PIC]) == Fraction(63, 64)
    assert kraft(m.MBTYPE_CODES[m.B_PIC]) == Fraction(63, 64)


# ------------------------------------------------------------- encoder
INV = {
    "addr": {v: c for c, v in m.ADDR_CODES.items()},
    "cbp": {v: c for c, v in m.CBP_CODES.items()},
    "mc": {v: c for c, v in m.MOTION_CODES.items()},
    "dmv": {v: c for c, v in m.DMV_CODES.items()},
    "dcl": {v: c for c, v in m.DC_LUMA_CODES.items()},
    "dcc": {v: c for c, v in m.DC_CHROMA_CODES.items()},
}
MBT = {t: {v: c for c, v in d.items()} for t, d in m.MBTYPE_CODES.items()}


def ubits(v: int, n: int) -> str:
    return format(v & ((1 << n) - 1), f"0{n}b") if n else ""


class Enc:
    """Writes one frame picture's slices; keeps an encoder-side PMV state."""

    def __init__(self, rng: random.Random, ptype: int, fcode, fpfd: int, conceal: int, ivf: int) -> None:
        self.r = rng
        self.ptype, self.fcode, self.fpfd, self.conceal, self.ivf = ptype, fcode, fpfd, conceal, ivf
        self.expected: list[int] = []

    def reset(self) -> None:
        self.pmv = [[[0, 0], [0, 0]], [[0, 0], [0, 0]]]  # [r][s][t]

    def mv_component(self, value: int, pred: int, fc: int) -> str:
        rs = fc - 1
        f = 1 << rs
        delta = value - pred
        if delta < -16 * f:
            delta += 32 * f
        elif delta > 16 * f - 1:
            delta -= 32 * f
        if delta == 0:
            return INV["mc"][0]
        mag = ((abs(delta) - 1) >> rs) + 1
        res = (abs(delta) - 1) & (f - 1)
        out = INV["mc"][mag] + ("1" if delta < 0 else "0")
        return out + ubits(res, rs)

    def rand_vec(self, fc: int) -> int:
        f = 1 << (fc - 1)
        r = self.r.random()
        if r < 0.12:  # range extremes exercise both wrap directions
            return self.r.choice((-16 * f, 16 * f - 1, -16 * f + 1, 16 * f - 2))
        if r < 0.4:
            return self.r.randint(-6, 6)
        return self.r.randint(-16 * f, 16 * f - 1)

    def motion_vectors(self, s: int, mt: int, emit: bool) -> str:
        fh, fv = self.fcode[2 * s], self.fcode[2 * s + 1]
        out = ""
        if mt == 2:  # frame
            vx, vy = self.rand_vec(fh), self.rand_vec(fv)
            out += self.mv_component(vx, self.pmv[0][s][0], fh)
            out += self.mv_component(vy, self.pmv[0][s][1], fv)
            for r in (0, 1):
                self.pmv[r][s] = [vx, vy]
            if emit:
                self.expected.append(vx)
        elif mt == 1:  # field: two vectors
            for r in (0, 1):
                out += str(self.r.randint(0, 1))  # motion_vertical_field_select
                vx, vy = self.rand_vec(fh), self.rand_vec(fv)
                out += self.mv_component(vx, self.pmv[r][s][0], fh)
                out += self.mv_component(vy, self.pmv[r][s][1] >> 1, fv)
                self.pmv[r][s] = [vx, vy * 2]
        else:  # dual prime
            vx, vy = self.rand_vec(fh), self.rand_vec(fv)
            out += self.mv_component(vx, self.pmv[0][s][0], fh) + INV["dmv"][self.r.choice((-1, 0, 1))]
            out += self.mv_component(vy, self.pmv[0][s][1] >> 1, fv) + INV["dmv"][self.r.choice((-1, 0, 1))]
            for r in (0, 1):
                self.pmv[r][s] = [vx, vy * 2]
        return out

    def block(self, intra: bool, chroma: bool) -> str:
        out = ""
        if intra:
            size = self.r.randint(0, 11)
            out += INV["dcc" if chroma else "dcl"][size] + ubits(self.r.getrandbits(11), size)
            table = m.B15 if self.ivf else [(0, 1, m.B14_RUN0_LEVEL1)] + m.B14
            eob = m.B15_EOB if self.ivf else m.B14_EOB
            idx = 0
        else:
            table = [(0, 1, m.B14_RUN0_LEVEL1)] + m.B14
            eob = m.B14_EOB
            idx = -1
        ncoef = self.r.choice((0, 1, 2, 5, 12, 30)) if intra else self.r.choice((1, 1, 2, 4, 9, 25))
        first = not intra
        for _ in range(ncoef):
            if self.r.random() < 0.15:
                run = self.r.randint(0, 6)
                if idx + run + 1 > 63:
                    break
                lev = self.r.choice((1, -1, 2047, -2047, self.r.randint(-2047, 2047) or 5))
                out += m.DCT_ESCAPE + ubits(run, 6) + ubits(lev, 12)
            else:
                run, lev, code = self.r.choice(table)
                if idx + run + 1 > 63:
                    break
                if first and run == 0 and lev == 1:
                    code = "1"  # first coefficient of a non-intra block
                out += code + str(self.r.randint(0, 1))
            idx += run + 1
            first = False
        if not intra and idx < 0:  # a coded non-intra block has >= 1 coefficient
            out += "1" + "0"
        return out + eob

    def macroblock(self, inc: int, first: bool) -> str:
        r = self.r
        out = ""
        x = inc
        while x > 33:
            out += m.ADDR_ESCAPE
            x -= 33
        out += INV["addr"][x]
        if not first and inc > 1 and self.ptype == m.P_PIC:
            self.reset()  # skipped P macroblocks reset the PMVs
        fl = r.choice(list(MBT[self.ptype]))
        out += MBT[self.ptype][fl]
        intra = bool(fl & m.F_INTRA)
        mt = 2
        if fl & (m.F_FWD | m.F_BWD) and not self.fpfd:
            choices = (1, 2, 3) if (self.ptype == m.P_PIC and not fl & m.F_BWD) else (1, 2)
            mt = r.choice(choices)
            out += ubits(mt, 2)
        if not self.fpfd and (intra or fl & m.F_PAT):
            out += str(r.randint(0, 1))
        if fl & m.F_QUANT:
            out += ubits(r.randint(1, 31), 5)
        if fl & m.F_FWD or (intra and self.conceal):
            out += self.motion_vectors(0, 2 if intra else mt, emit=(not intra and mt == 2))
        if fl & m.F_BWD:
            out += self.motion_vectors(1, mt, emit=False)
        if intra and self.conceal:
            out += "1"
        if fl & m.F_PAT:
            cbp = r.randint(0, 63)
            out += INV["cbp"][cbp]
        elif intra:
            cbp = 63
        else:
            cbp = 0
        if intra and not self.conceal:
            self.reset()
        if self.ptype == m.P_PIC and not intra and not fl & m.F_FWD:
            self.reset()
        for i in range(6):
            if cbp & (32 >> i):
                out += self.block(intra, i >= 4)
        return out

    def slice(self, row: int, start: int, end: int, mbw: int) -> bytes:
        """Slice covering macroblock columns start..end of `row` (1-based)."""
        while True:
            saved = list(self.expected)
            self.reset()
            bits = ubits(self.r.randint(1, 31), 5)
            if self.r.random() < 0.3:
                bits += "1" + str(self.r.randint(0, 1)) + "0000000"
                for _ in range(self.r.randint(0, 2)):
                    bits += "1" + ubits(self.r.getrandbits(8), 8)
            bits += "0"
            col = start
            bits += self.macroblock(col + 1, True)  # increment from the slice origin
            while col < end:
                if self.ptype != m.I_PIC and end - col > 1 and self.r.random() < 0.2:
                    step = self.r.randint(2, end - col)
                else:
                    step = 1
                col += step
                bits += self.macroblock(step, False)
            if "0" * 23 in bits:  # would emulate a start code: regenerate
                self.expected = saved
                continue
            bits += "0" * (-len(bits) % 8)
            return int(bits, 2).to_bytes(len(bits) // 8, "big")


def start(code: int) -> bytes:
    return b"\x00\x00\x01" + bytes([code])


def bits_to_bytes(bits: str) -> bytes:
    bits += "0" * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, "big")


def sequence_header() -> bytes:
    b = ubits(368, 12) + ubits(480, 12) + ubits(2, 4) + ubits(4, 4) + ubits(8750, 18) + "1" + ubits(112, 10) + "000"
    e = ubits(1, 4) + ubits(0x48, 8) + "0" + ubits(1, 2) + "0000" + ubits(0, 12) + "1" + ubits(0, 8) + "0" + ubits(0, 7)
    return start(m.SEQ_HEADER) + bits_to_bytes(b) + start(m.EXTENSION) + bits_to_bytes(e)


def gop_header() -> bytes:
    return start(m.GOP) + bits_to_bytes(ubits(0, 25) + "10")


def picture(rng: random.Random, tr: int, ptype: int, fpfd: int, conceal: int, ivf: int, expected: list) -> bytes:
    fcode = {m.I_PIC: (15, 15, 15, 15) if not conceal else (7, 5, 15, 15),
             m.P_PIC: m.EXPECTED_FCODES[m.P_PIC], m.B_PIC: m.EXPECTED_FCODES[m.B_PIC]}[ptype]
    h = ubits(tr, 10) + ubits(ptype, 3) + ubits(0xFFFF, 16)
    if ptype >= 2:
        h += "0111"
    if ptype == 3:
        h += "0111"
    h += "0"
    ext = (ubits(8, 4) + "".join(ubits(f, 4) for f in fcode) + ubits(0, 2) + ubits(3, 2) + "1"
           + str(fpfd) + str(conceal) + "0" + str(ivf) + "0" + "0" + "0" + "0" + "0")
    out = [start(m.PICTURE) + bits_to_bytes(h), start(m.EXTENSION) + bits_to_bytes(ext)]
    enc = Enc(rng, ptype, fcode, fpfd, conceal, ivf)
    mbw = 23
    for row in range(1, 31):
        cuts = sorted(rng.sample(range(1, mbw), rng.choice((0, 0, 1, 2))))
        bounds = [0] + cuts + [mbw]
        for a, z in zip(bounds, bounds[1:]):
            body = enc.slice(row, a, z - 1, mbw)
            out.append(start(row) + body + (b"\x00" if rng.random() < 0.2 else b""))
    if ptype != m.I_PIC:
        expected.extend(enc.expected)
    return b"".join(out)


def program_stream(rng: random.Random, es: bytes) -> bytes:
    out = []
    pos = 0
    while pos < len(es):
        n = rng.randint(200, 2000)
        chunk = es[pos:pos + n]
        pos += n
        pack = start(m.PACK) + bytes([0x44, 0, 4, 0, 4, 1, 0x01, 0x89, 0xC3, 0xF8])
        pes = start(m.VIDEO_STREAM) + (len(chunk) + 3).to_bytes(2, "big") + b"\x80\x00\x00" + chunk
        out.append(pack + pes)
        if rng.random() < 0.3:
            audio = bytes(rng.getrandbits(8) for _ in range(50))
            out.append(start(0xC0) + (len(audio) + 3).to_bytes(2, "big") + b"\x80\x00\x00" + audio)
    out.append(start(m.END_CODE))
    return b"".join(out)


def build_stream(seed: int) -> tuple[bytes, list[int]]:
    rng = random.Random(seed)
    expected: list[int] = []
    es = [sequence_header(), gop_header()]
    seq = [(m.I_PIC, 2), (m.B_PIC, 0), (m.B_PIC, 1), (m.P_PIC, 5), (m.B_PIC, 3), (m.B_PIC, 4), (m.P_PIC, 6)]
    for k, (pt, tr) in enumerate(seq):
        fpfd = (seed + k) % 3 == 0
        conceal = int(pt == m.I_PIC and seed % 2 == 1)
        es.append(picture(rng, tr, pt, int(fpfd), conceal, rng.randint(0, 1), expected))
    es.append(start(m.SEQ_END))
    return program_stream(rng, b"".join(es)), expected


def check_streams() -> None:
    total = 0
    for seed in range(4):
        ps, expected = build_stream(seed)
        vals, st = m.decode_file(ps)
        assert list(vals) == expected, f"seed {seed}: {len(vals)} decoded vs {len(expected)} expected"
        assert verify_reader.decode(ps) == expected, f"seed {seed}: independent reader differs"
        assert st["pictures"] == 7 and not m.profile_problems(st), st
        assert st["field_mbs"] > 0 and st["skipped"] > 0 and st["intra_mbs"] > 0 and st["nomc_mbs"] > 0, st
        if seed % 3 != 0:
            assert st["dual_prime_mbs"] > 0, st
        total += len(vals)
        if seed == 0:
            # truncation inside the stream must be fatal
            try:
                m.decode_file(ps[: len(ps) // 2])
            except m.FormatError:
                pass
            else:
                raise AssertionError("truncated stream accepted")
            # deleting one byte inside slice data must desynchronise the parser
            es, _ = m.demux_video(ps)
            rng = random.Random(99)
            fatal = tried = 0
            while tried < 30:
                j = es.find(b"\x00\x00\x01\x05", rng.randint(0, len(es) // 2))
                nxt = es.find(b"\x00\x00\x01", j + 4)
                if j < 0 or nxt - j < 40:
                    continue
                k = rng.randint(j + 8, nxt - 8)
                mut = es[:k] + es[k + 1:]
                if b"\x00\x00\x01" in mut[k - 3:k + 3]:
                    continue
                tried += 1
                try:
                    v2, _ = m.parse_video(mut)
                except m.FormatError:
                    fatal += 1
                    continue
                # A deletion inside DCT coefficient data can resynchronise
                # within the block (self-synchronising VLCs); such a stream is
                # syntactically valid and its vectors are unaffected.
            assert fatal >= 15, f"only {fatal}/30 byte deletions detected"
    assert total > 2000, total


def check_reconstruction() -> None:
    # 7.6.3.1 wrap examples, f_code 7 (f = 64, range [-1024, 1023]).
    assert m._mv_component(7, 16, 63, 1000) == 1000 + 15 * 64 + 63 + 1 - 2048
    assert m._mv_component(7, -1, 0, -1024) == -1025 + 2048
    assert m._mv_component(1, 3, 0, 5) == 8
    assert m._mv_component(1, 16, 0, 15) == 31 - 32


def check_escape_increment() -> None:
    # macroblock_escape (+33) is unreachable with 23 macroblocks per row; test
    # it directly on a wide synthetic row.
    rng = random.Random(5)
    enc = Enc(rng, m.P_PIC, m.EXPECTED_FCODES[m.P_PIC], 1, 0, 0)
    enc.reset()
    bits = ubits(3, 5) + "0" + enc.macroblock(1, True)
    bits += enc.macroblock(40, False) + enc.macroblock(70, False)
    bits += "0" * (-len(bits) % 8)
    body = int(bits, 2).to_bytes(len(bits) // 8, "big")
    pic = {"type": m.P_PIC, "fpfd": 1, "conceal": 0, "ivf": 0, "fcode": m.EXPECTED_FCODES[m.P_PIC], "mb_width": 120}
    from array import array
    out = array("h")
    st = m.new_stats()
    first, last = m.decode_slice(body, 1, pic, out, st)
    assert (first, last) == (0, 110) and st["skipped"] == 39 + 69 and list(out) == enc.expected


def main() -> int:
    check_tables()
    check_reconstruction()
    check_escape_increment()
    check_streams()
    print("selftest=ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
