#!/usr/bin/env python3
"""Pure-stdlib MPEG-2 program-stream demuxer and macroblock-layer parser that
reconstructs forward motion vectors (ISO/IEC 13818-1 / 13818-2).

Primary decoder used by discover.sh (head probe), download.sh (semantic head
check) and build.sh (decode of each whole file).

Stage 1 - program stream (13818-1 2.5.3): pack headers (0xBA), system headers
(0xBB) and PES packets back to back; only stream_id 0xE0 payloads are kept.
Lost sync or a packet running past the buffer is fatal (a range-GET prefix may
end inside one packet; that packet is dropped).

Stage 2 - video elementary stream (13818-2 6.2): sequence header/extension,
GOP, picture header and picture coding extension are parsed field by field;
every slice is decoded macroblock by macroblock:
  macroblock_address_increment (Table B.1, with escape), macroblock_type
  (B.2/B.3/B.4), frame_motion_type, dct_type, quantiser_scale_code,
  motion_vectors (motion_code B.10, motion_residual, dmvector B.11,
  motion_vertical_field_select), marker bit after concealment vectors,
  coded_block_pattern (B.9), and every block: dct_dc_size (B.12/B.13) +
  dct_dc_differential for intra blocks, then DCT coefficients with Table B.14
  (non-intra, or intra with intra_vlc_format 0; non-intra first coefficient
  rule '1s') or Table B.15 (intra with intra_vlc_format 1), 24-bit escapes
  (6-bit run, 12-bit signed level, 0 and -2048 forbidden) and end_of_block.
Motion vectors are reconstructed per 7.6.3.1 (delta from motion_code and
residual, PMV prediction, wrap into [-16*f, 16*f-1]) with the PMV updates of
7.6.3.2/7.6.3.3 and the resets of 7.6.3.4 (slice start, intra macroblock
without concealment vectors, P-picture No-MC macroblock, P-picture skipped
macroblock).

Integrity: every slice must end bit-exact - after the last macroblock only
zero bits may remain before the next byte-aligned start code - every picture
must be covered by its slices exactly once (macroblock addresses 0..N-1), and
every VLC must be valid. Any violation raises FormatError.

Emitted value: for P and B frame pictures, the horizontal component
vector'[0][0][0] (half-pel units) of every coded macroblock with
macroblock_motion_forward = 1 and frame motion (frame_pred_frame_dct = 1, or
frame_motion_type = 'frame'). Field-motion and dual-prime macroblocks are
fully parsed (their PMV updates are applied) but not emitted; skipped
macroblocks, No-MC macroblocks, intra macroblocks, concealment vectors and
backward vectors are not emitted.
"""
from __future__ import annotations

import sys
from array import array

# ---------------------------------------------------------------- constants
PACK = 0xBA
SYSTEM_HEADER = 0xBB
END_CODE = 0xB9
VIDEO_STREAM = 0xE0
SEQ_HEADER = 0xB3
SEQ_END = 0xB7
EXTENSION = 0xB5
USER_DATA = 0xB2
GOP = 0xB8
PICTURE = 0x00

I_PIC, P_PIC, B_PIC = 1, 2, 3
F_QUANT, F_FWD, F_BWD, F_PAT, F_INTRA = 1, 2, 4, 8, 16

# Pinned encoder profile (homogeneity): every sequence header, sequence
# extension and picture coding extension of a kept file must match.
EXPECTED_SEQ = (368, 480, 4)            # horizontal_size, vertical_size, frame_rate_code (29.97)
EXPECTED_BIT_RATE = 3_500_000           # bit/s, (bit_rate_extension << 18 | bit_rate_value) * 400
EXPECTED_SEQ_EXT = (0x48, 0, 1, 0, 0)   # MP@ML, interlaced sequence, 4:2:0, no size extension
EXPECTED_FCODES = {P_PIC: (7, 5, 15, 15), B_PIC: (7, 5, 7, 5)}


class FormatError(Exception):
    """Bitstream violates the syntax (desync, invalid VLC, bad structure)."""


class ProfileError(Exception):
    """Valid bitstream outside the pinned encoder profile (file is excluded)."""


# ------------------------------------------------------------- VLC tables
# Code strings transcribed from ISO/IEC 13818-2 Annex B.

# Table B.1 macroblock_address_increment
ADDR_CODES = {
    "1": 1, "011": 2, "010": 3, "0011": 4, "0010": 5, "00011": 6, "00010": 7,
    "0000111": 8, "0000110": 9, "00001011": 10, "00001010": 11, "00001001": 12,
    "00001000": 13, "00000111": 14, "00000110": 15, "0000010111": 16,
    "0000010110": 17, "0000010101": 18, "0000010100": 19, "0000010011": 20,
    "0000010010": 21, "00000100011": 22, "00000100010": 23, "00000100001": 24,
    "00000100000": 25, "00000011111": 26, "00000011110": 27, "00000011101": 28,
    "00000011100": 29, "00000011011": 30, "00000011010": 31, "00000011001": 32,
    "00000011000": 33,
}
ADDR_ESCAPE = "00000001000"

# Tables B.2 / B.3 / B.4 macroblock_type -> flags
MBTYPE_CODES = {
    I_PIC: {"1": F_INTRA, "01": F_QUANT | F_INTRA},
    P_PIC: {
        "1": F_FWD | F_PAT, "01": F_PAT, "001": F_FWD, "00011": F_INTRA,
        "00010": F_QUANT | F_FWD | F_PAT, "00001": F_QUANT | F_PAT,
        "000001": F_QUANT | F_INTRA,
    },
    B_PIC: {
        "10": F_FWD | F_BWD, "11": F_FWD | F_BWD | F_PAT, "010": F_BWD,
        "011": F_BWD | F_PAT, "0010": F_FWD, "0011": F_FWD | F_PAT,
        "00011": F_INTRA, "00010": F_QUANT | F_FWD | F_BWD | F_PAT,
        "000011": F_QUANT | F_FWD | F_PAT, "000010": F_QUANT | F_BWD | F_PAT,
        "000001": F_QUANT | F_INTRA,
    },
}

# Table B.9 coded_block_pattern (4:2:0)
CBP_CODES = {
    "111": 60, "1101": 4, "1100": 8, "1011": 16, "1010": 32, "10011": 12,
    "10010": 48, "10001": 20, "10000": 40, "01111": 28, "01110": 44,
    "01101": 52, "01100": 56, "01011": 1, "01010": 61, "01001": 2,
    "01000": 62, "001111": 24, "001110": 36, "001101": 3, "001100": 63,
    "0010111": 5, "0010110": 9, "0010101": 17, "0010100": 33, "0010011": 6,
    "0010010": 10, "0010001": 18, "0010000": 34, "00011111": 7,
    "00011110": 11, "00011101": 19, "00011100": 35, "00011011": 13,
    "00011010": 49, "00011001": 21, "00011000": 41, "00010111": 14,
    "00010110": 50, "00010101": 22, "00010100": 42, "00010011": 15,
    "00010010": 51, "00010001": 23, "00010000": 43, "00001111": 25,
    "00001110": 37, "00001101": 26, "00001100": 38, "00001011": 29,
    "00001010": 45, "00001001": 53, "00001000": 57, "00000111": 30,
    "00000110": 46, "00000101": 54, "00000100": 58, "000000111": 31,
    "000000110": 47, "000000101": 55, "000000100": 59, "000000011": 27,
    "000000010": 39, "000000001": 0,
}

# Table B.10 motion_code magnitude (sign bit follows for non-zero codes)
MOTION_CODES = {
    "1": 0, "01": 1, "001": 2, "0001": 3, "000011": 4, "0000101": 5,
    "0000100": 6, "0000011": 7, "000001011": 8, "000001010": 9,
    "000001001": 10, "0000010001": 11, "0000010000": 12, "0000001111": 13,
    "0000001110": 14, "0000001101": 15, "0000001100": 16,
}

# Table B.11 dmvector
DMV_CODES = {"0": 0, "10": 1, "11": -1}

# Tables B.12 / B.13 dct_dc_size
DC_LUMA_CODES = {
    "100": 0, "00": 1, "01": 2, "101": 3, "110": 4, "1110": 5, "11110": 6,
    "111110": 7, "1111110": 8, "11111110": 9, "111111110": 10, "111111111": 11,
}
DC_CHROMA_CODES = {
    "00": 0, "01": 1, "10": 2, "110": 3, "1110": 4, "11110": 5, "111110": 6,
    "1111110": 7, "11111110": 8, "111111110": 9, "1111111110": 10,
    "1111111111": 11,
}

# Table B.14 DCT coefficients table zero: (run, level) -> code without sign.
# '1s' (run 0, level 1) for the first coefficient of non-intra blocks and
# '11s' elsewhere are handled separately; '10' is end_of_block.
B14 = [
    (0, 2, "0100"), (1, 1, "011"), (2, 1, "0101"), (0, 3, "00101"),
    (3, 1, "00111"), (4, 1, "00110"), (1, 2, "000110"), (5, 1, "000111"),
    (6, 1, "000101"), (7, 1, "000100"), (0, 4, "0000110"), (2, 2, "0000100"),
    (8, 1, "0000111"), (9, 1, "0000101"), (0, 5, "00100110"),
    (0, 6, "00100001"), (1, 3, "00100101"), (3, 2, "00100100"),
    (10, 1, "00100111"), (11, 1, "00100011"), (12, 1, "00100010"),
    (13, 1, "00100000"), (0, 7, "0000001010"), (1, 4, "0000001100"),
    (2, 3, "0000001011"), (4, 2, "0000001111"), (5, 2, "0000001001"),
    (14, 1, "0000001110"), (15, 1, "0000001101"), (16, 1, "0000001000"),
    (0, 8, "000000011101"), (0, 9, "000000011000"), (0, 10, "000000010011"),
    (0, 11, "000000010000"), (1, 5, "000000011011"), (2, 4, "000000010100"),
    (3, 3, "000000011100"), (4, 3, "000000010010"), (6, 2, "000000011110"),
    (7, 2, "000000010101"), (8, 2, "000000010001"), (17, 1, "000000011111"),
    (18, 1, "000000011010"), (19, 1, "000000011001"), (20, 1, "000000010111"),
    (21, 1, "000000010110"), (0, 12, "0000000011010"), (0, 13, "0000000011001"),
    (0, 14, "0000000011000"), (0, 15, "0000000010111"), (1, 6, "0000000010110"),
    (1, 7, "0000000010101"), (2, 5, "0000000010100"), (3, 4, "0000000010011"),
    (5, 3, "0000000010010"), (9, 2, "0000000010001"), (10, 2, "0000000010000"),
    (22, 1, "0000000011111"), (23, 1, "0000000011110"), (24, 1, "0000000011101"),
    (25, 1, "0000000011100"), (26, 1, "0000000011011"),
    (0, 16, "00000000011111"), (0, 17, "00000000011110"),
    (0, 18, "00000000011101"), (0, 19, "00000000011100"),
    (0, 20, "00000000011011"), (0, 21, "00000000011010"),
    (0, 22, "00000000011001"), (0, 23, "00000000011000"),
    (0, 24, "00000000010111"), (0, 25, "00000000010110"),
    (0, 26, "00000000010101"), (0, 27, "00000000010100"),
    (0, 28, "00000000010011"), (0, 29, "00000000010010"),
    (0, 30, "00000000010001"), (0, 31, "00000000010000"),
    (0, 32, "000000000011000"), (0, 33, "000000000010111"),
    (0, 34, "000000000010110"), (0, 35, "000000000010101"),
    (0, 36, "000000000010100"), (0, 37, "000000000010011"),
    (0, 38, "000000000010010"), (0, 39, "000000000010001"),
    (0, 40, "000000000010000"), (1, 8, "000000000011111"),
    (1, 9, "000000000011110"), (1, 10, "000000000011101"),
    (1, 11, "000000000011100"), (1, 12, "000000000011011"),
    (1, 13, "000000000011010"), (1, 14, "000000000011001"),
    (1, 15, "0000000000010011"), (1, 16, "0000000000010010"),
    (1, 17, "0000000000010001"), (1, 18, "0000000000010000"),
    (6, 3, "0000000000010100"), (11, 2, "0000000000011010"),
    (12, 2, "0000000000011001"), (13, 2, "0000000000011000"),
    (14, 2, "0000000000010111"), (15, 2, "0000000000010110"),
    (16, 2, "0000000000010101"), (27, 1, "0000000000011111"),
    (28, 1, "0000000000011110"), (29, 1, "0000000000011101"),
    (30, 1, "0000000000011100"), (31, 1, "0000000000011011"),
]
B14_RUN0_LEVEL1 = "11"
B14_EOB = "10"

# Table B.15 DCT coefficients table one: entries that differ from B.14.
_B15_DIFF = {
    (0, 1): "10", (0, 2): "110", (0, 3): "0111", (0, 4): "11100",
    (0, 5): "11101", (0, 6): "000101", (0, 7): "000100", (0, 8): "1111011",
    (0, 9): "1111100", (0, 10): "00100011", (0, 11): "00100010",
    (0, 12): "11111010", (0, 13): "11111011", (0, 14): "11111110",
    (0, 15): "11111111", (1, 1): "010", (1, 2): "00110", (1, 3): "1111001",
    (1, 4): "00100111", (1, 5): "00100000", (2, 1): "00101", (2, 2): "0000111",
    (2, 3): "11111100", (2, 4): "0000001100", (3, 1): "00111",
    (3, 2): "00100110", (4, 1): "000110", (4, 2): "11111101", (5, 1): "000111",
    (5, 2): "000000100", (6, 1): "0000110", (7, 1): "0000100", (8, 1): "0000101",
    (9, 1): "1111000", (10, 1): "1111010", (11, 1): "00100001",
    (12, 1): "00100101", (13, 1): "00100100", (14, 1): "000000101",
    (15, 1): "000000111", (16, 1): "0000001101",
}
B15 = [(r, l, _B15_DIFF.get((r, l), c)) for (r, l, c) in [(0, 1, B14_RUN0_LEVEL1)] + B14]
B15_EOB = "0110"
DCT_ESCAPE = "000001"


def _fixed_table(codes: dict, width: int, sign: bool = False) -> list:
    """Lookup list indexed by the next `width` bits -> (value, length) or None."""
    tab = [None] * (1 << width)
    for code, val in codes.items():
        variants = [(code, val)]
        if sign and val != 0:
            variants = [(code + "0", val), (code + "1", -val)]
        for c, v in variants:
            L = len(c)
            if L > width:
                raise ValueError(f"code {c} longer than table width {width}")
            base = int(c, 2) << (width - L)
            for k in range(1 << (width - L)):
                if tab[base + k] is not None:
                    raise ValueError(f"code {c} is not prefix-free")
                tab[base + k] = (v, L)
    return tab


ESC_ENTRY = (-2, 0, 6)
EOB_ENTRY = (-1, 0, 0)


def _dct_table(entries: list, eob: str) -> list:
    """17-bit lookup -> (run, signed level, total length incl. sign) / EOB / escape."""
    tab = [None] * (1 << 17)

    def put(code: str, val: tuple) -> None:
        L = len(code)
        base = int(code, 2) << (17 - L)
        for k in range(1 << (17 - L)):
            if tab[base + k] is not None:
                raise ValueError(f"DCT code {code} is not prefix-free")
            tab[base + k] = val

    put(eob, (-1, 0, len(eob)))
    put(DCT_ESCAPE, ESC_ENTRY)
    for run, level, code in entries:
        put(code + "0", (run, level, len(code) + 1))
        put(code + "1", (run, -level, len(code) + 1))
    return tab


ADDR_TAB = _fixed_table(dict(ADDR_CODES, **{ADDR_ESCAPE: 33 + 1000}), 11)
MBTYPE_TAB = {k: _fixed_table(v, 6) for k, v in MBTYPE_CODES.items()}
CBP_TAB = _fixed_table(CBP_CODES, 9)
MC_TAB = _fixed_table(MOTION_CODES, 11, sign=True)
DMV_TAB = _fixed_table(DMV_CODES, 2)
DCL_TAB = _fixed_table(DC_LUMA_CODES, 9)
DCC_TAB = _fixed_table(DC_CHROMA_CODES, 10)
T14 = _dct_table([(0, 1, B14_RUN0_LEVEL1)] + B14, B14_EOB)
T15 = _dct_table(B15, B15_EOB)


# ---------------------------------------------------------------- demux
def demux_video(data, allow_truncated_tail: bool = False) -> tuple[bytes, dict]:
    """Return (video elementary stream, stats)."""
    n = len(data)
    pos = 0
    out = []
    st = {"packs": 0, "video_pes": 0, "other_pes": {}, "end_code": 0, "truncated_tail": False}
    while pos < n:
        if pos + 4 > n:
            if allow_truncated_tail:
                st["truncated_tail"] = True
                break
            raise FormatError(f"trailing {n - pos} bytes after last packet at {pos}")
        if data[pos] != 0 or data[pos + 1] != 0 or data[pos + 2] != 1:
            raise FormatError(f"lost program-stream sync at byte {pos}")
        sid = data[pos + 3]
        if sid == PACK:
            if pos + 14 > n:
                if allow_truncated_tail:
                    st["truncated_tail"] = True
                    break
                raise FormatError(f"truncated pack header at {pos}")
            if data[pos + 4] >> 6 != 1:
                raise FormatError(f"not an MPEG-2 pack header at {pos}")
            pos += 14 + (data[pos + 13] & 7)
            st["packs"] += 1
            continue
        if sid == END_CODE:
            st["end_code"] += 1
            pos += 4
            continue
        if sid < 0xBB:
            raise FormatError(f"unexpected start code 0x{sid:02X} in program stream at {pos}")
        if pos + 6 > n:
            if allow_truncated_tail:
                st["truncated_tail"] = True
                break
            raise FormatError(f"truncated packet header at {pos}")
        length = (data[pos + 4] << 8) | data[pos + 5]
        end = pos + 6 + length
        if end > n:
            if allow_truncated_tail:
                st["truncated_tail"] = True
                break
            raise FormatError(f"packet 0x{sid:02X} at {pos} runs past end of buffer")
        if sid == VIDEO_STREAM:
            q = pos + 6
            if length == 0 or data[q] >> 6 != 2:
                raise FormatError(f"video packet at {pos} is not an MPEG-2 PES packet")
            start = q + 3 + data[q + 2]
            if start > end:
                raise FormatError(f"PES header longer than packet at {pos}")
            out.append(data[start:end])
            st["video_pes"] += 1
        elif sid != SYSTEM_HEADER:
            key = f"0x{sid:02X}"
            st["other_pes"][key] = st["other_pes"].get(key, 0) + 1
        pos = end
    return b"".join(out), st


# ----------------------------------------------------------- bit helpers
class _Bits:
    """Plain MSB-first reader for headers (not used on slice data)."""

    def __init__(self, b: bytes) -> None:
        self.v = int.from_bytes(b, "big")
        self.n = len(b) * 8
        self.p = 0

    def u(self, k: int) -> int:
        if self.p + k > self.n:
            raise FormatError("header truncated")
        r = (self.v >> (self.n - self.p - k)) & ((1 << k) - 1)
        self.p += k
        return r


def _mv_component(fc: int, code: int, res: int, pred: int) -> int:
    """7.6.3.1 vector reconstruction for one component (used by self-test)."""
    r_size = fc - 1
    f = 1 << r_size
    if f == 1 or code == 0:
        delta = code
    else:
        delta = ((abs(code) - 1) * f) + res + 1
        if code < 0:
            delta = -delta
    v = pred + delta
    if v < -16 * f:
        v += 32 * f
    elif v > 16 * f - 1:
        v -= 32 * f
    return v


# ---------------------------------------------------------- slice decode
def decode_slice(b: bytes, row: int, pic: dict, out: array, st: dict) -> tuple[int, int]:
    """Decode one slice (bytes after the slice start code up to the next start
    code). Appends emitted forward horizontal vectors to `out`. Returns the
    (first, last) macroblock address covered."""
    n = len(b)
    bb = b + b"\x00" * 8
    fb = int.from_bytes
    w = [fb(bb[i:i + 4], "big") for i in range(n + 4)]
    nbits = n * 8
    ptype = pic["type"]
    fpfd = pic["fpfd"]
    conceal = pic["conceal"]
    tdct = T15 if pic["ivf"] else T14
    fc00, fc01, fc10, fc11 = pic["fcode"]
    mbw = pic["mb_width"]
    mbtab = MBTYPE_TAB[ptype]
    emit = ptype != I_PIC
    is_p = ptype == P_PIC
    ADDR, CBP, MC, DCL, DCC, DMV = ADDR_TAB, CBP_TAB, MC_TAB, DCL_TAB, DCC_TAB, DMV_TAB

    p = 0
    # slice header: quantiser_scale_code, optional intra_slice block, extra_bit_slice
    p += 5
    if (w[p >> 3] >> (31 - (p & 7))) & 1:
        p += 9
        while (w[p >> 3] >> (31 - (p & 7))) & 1:
            p += 9
    if (w[p >> 3] >> (31 - (p & 7))) & 1:
        raise FormatError("extra_bit_slice is not 0")
    p += 1

    # PMV[r][s][t] reset at slice start
    f0x = f0y = f1x = f1y = b0x = b0y = b1x = b1y = 0
    prev = (row - 1) * mbw - 1
    first = -1
    n_skip = n_fwd = n_field = n_dp = n_intra = n_nomc = n_coef = 0
    while True:
        # ---- macroblock_address_increment
        inc = 0
        while True:
            e = ADDR[(w[p >> 3] >> (21 - (p & 7))) & 0x7FF]
            if e is None:
                raise FormatError(f"invalid macroblock_address_increment at bit {p} row {row}")
            p += e[1]
            if e[0] > 33:
                inc += 33
                continue
            inc += e[0]
            break
        addr = prev + inc
        if first < 0:
            first = addr
        elif inc > 1:
            if ptype == I_PIC:
                raise FormatError("skipped macroblock in I picture")
            n_skip += inc - 1
            if is_p:
                f0x = f0y = f1x = f1y = b0x = b0y = b1x = b1y = 0
        prev = addr
        # ---- macroblock_modes
        e = mbtab[(w[p >> 3] >> (26 - (p & 7))) & 0x3F]
        if e is None:
            raise FormatError(f"invalid macroblock_type at bit {p} row {row}")
        p += e[1]
        fl = e[0]
        intra = fl & F_INTRA
        mt = 2
        if fl & (F_FWD | F_BWD):
            if not fpfd:
                mt = (w[p >> 3] >> (30 - (p & 7))) & 3
                p += 2
                if mt == 0:
                    raise FormatError("reserved frame_motion_type")
        if not fpfd and (intra or fl & F_PAT):
            p += 1  # dct_type
        if fl & F_QUANT:
            if not (w[p >> 3] >> (27 - (p & 7))) & 0x1F:
                raise FormatError("quantiser_scale_code 0")
            p += 5
        # ---- motion vectors: s = 0 (forward, or concealment), s = 1 (backward)
        for s in (0, 1):
            if s == 0:
                if not (fl & F_FWD or (intra and conceal)):
                    continue
                fch, fcv = fc00, fc01
            else:
                if not fl & F_BWD:
                    continue
                fch, fcv = fc10, fc11
            if fch == 15 or fcv == 15:
                raise FormatError("motion vector with f_code 15")
            if s == 0:
                pr = (f0x, f0y, f1x, f1y)
            else:
                pr = (b0x, b0y, b1x, b1y)
            nv = 2 if mt == 1 else 1
            res_v = []
            for r in range(nv):
                if mt == 1:
                    p += 1  # motion_vertical_field_select[r][s]
                if mt == 3 and ptype != P_PIC:
                    raise FormatError("dual-prime outside a P picture")
                comps = []
                for t in (0, 1):
                    e = MC[(w[p >> 3] >> (21 - (p & 7))) & 0x7FF]
                    if e is None:
                        raise FormatError(f"invalid motion_code at bit {p} row {row}")
                    p += e[1]
                    code = e[0]
                    fc = fch if t == 0 else fcv
                    rs = fc - 1
                    f = 1 << rs
                    if rs and code:
                        res = (w[p >> 3] >> (32 - rs - (p & 7))) & (f - 1)
                        p += rs
                        delta = ((abs(code) - 1) << rs) + res + 1
                        if code < 0:
                            delta = -delta
                    else:
                        delta = code
                    if mt == 3:
                        e2 = DMV[(w[p >> 3] >> (30 - (p & 7))) & 3]
                        p += e2[1]
                    pred = pr[2 * r + t]
                    if t == 1 and mt != 2:
                        pred >>= 1  # field vector in a frame picture: PMV DIV 2
                    v = pred + delta
                    if v < -16 * f:
                        v += 32 * f
                    elif v > 16 * f - 1:
                        v -= 32 * f
                    comps.append(v)
                res_v.append(comps)
            if mt == 2:
                hx, vy = res_v[0]
                npr = (hx, vy, hx, vy)
                if s == 0 and emit and not intra:
                    out.append(hx)
                    n_fwd += 1
            elif mt == 1:
                npr = (res_v[0][0], res_v[0][1] * 2, res_v[1][0], res_v[1][1] * 2)
                n_field += 1
            else:
                hx, vy = res_v[0]
                npr = (hx, vy * 2, hx, vy * 2)
                n_dp += 1
            if s == 0:
                f0x, f0y, f1x, f1y = npr
            else:
                b0x, b0y, b1x, b1y = npr
        if intra and conceal:
            if not (w[p >> 3] >> (31 - (p & 7))) & 1:
                raise FormatError("missing marker bit after concealment vectors")
            p += 1
        # ---- coded_block_pattern
        if fl & F_PAT:
            e = CBP[(w[p >> 3] >> (23 - (p & 7))) & 0x1FF]
            if e is None:
                raise FormatError(f"invalid coded_block_pattern at bit {p} row {row}")
            p += e[1]
            cbp = e[0]
        elif intra:
            cbp = 63
        else:
            cbp = 0
        # ---- PMV resets (7.6.3.4)
        if intra:
            n_intra += 1
            if not conceal:
                f0x = f0y = f1x = f1y = b0x = b0y = b1x = b1y = 0
        elif is_p and not fl & F_FWD:
            n_nomc += 1
            f0x = f0y = f1x = f1y = b0x = b0y = b1x = b1y = 0
        # ---- blocks
        if cbp:
            for i in range(6):
                if not cbp & (32 >> i):
                    continue
                if intra:
                    if i < 4:
                        e = DCL[(w[p >> 3] >> (23 - (p & 7))) & 0x1FF]
                    else:
                        e = DCC[(w[p >> 3] >> (22 - (p & 7))) & 0x3FF]
                    if e is None:
                        raise FormatError(f"invalid dct_dc_size at bit {p} row {row}")
                    p += e[1] + e[0]
                    tab = tdct
                    idx = 0
                else:
                    tab = T14
                    if (w[p >> 3] >> (31 - (p & 7))) & 1:
                        p += 2  # first coefficient '1s': run 0, level +-1
                        idx = 0
                    else:
                        idx = -1
                while True:
                    e = tab[(w[p >> 3] >> (15 - (p & 7))) & 0x1FFFF]
                    if e is None:
                        raise FormatError(f"invalid DCT coefficient code at bit {p} row {row}")
                    run = e[0]
                    if run >= 0:
                        p += e[2]
                        idx += run + 1
                    elif run == -1:
                        p += e[2]
                        break
                    else:
                        p += 6
                        q = (w[p >> 3] >> (14 - (p & 7))) & 0x3FFFF
                        p += 18
                        lev = q & 0xFFF
                        if lev == 0 or lev == 0x800:
                            raise FormatError(f"forbidden escape level at bit {p} row {row}")
                        idx += (q >> 12) + 1
                    n_coef += 1
                    if idx > 63:
                        raise FormatError(f"more than 64 coefficients in a block at bit {p} row {row}")
        if p > nbits:
            raise FormatError(f"slice overrun at row {row}")
        # next_start_code: 23 zero bits end the slice
        if not (w[p >> 3] >> (9 - (p & 7))) & 0x7FFFFF:
            break
    # ---- bit-exact end: only zero stuffing may remain
    k = p >> 3
    if k < n and (b[k] & ((1 << (8 - (p & 7))) - 1)):
        raise FormatError(f"slice row {row} ends with unconsumed bits")
    if b[k + 1:].strip(b"\x00"):
        raise FormatError(f"slice row {row} ends with unconsumed bytes")
    if addr // mbw != row - 1:
        raise FormatError(f"slice row {row} runs into another macroblock row")
    st["skipped"] += n_skip
    st["emitted"] += n_fwd
    st["field_mbs"] += n_field
    st["dual_prime_mbs"] += n_dp
    st["intra_mbs"] += n_intra
    st["nomc_mbs"] += n_nomc
    st["coefficients"] += n_coef
    return first, addr


# ---------------------------------------------------------- picture layer
def new_stats() -> dict:
    return {
        "sequence_headers": set(), "bit_rates": set(), "sequence_extensions": set(),
        "pictures": 0, "picture_types": {"I": 0, "P": 0, "B": 0}, "gops": 0,
        "picture_structure": {}, "frame_pred_frame_dct": {}, "fcodes": set(),
        "intra_vlc_format": {}, "concealment": {}, "slices": 0, "macroblocks": 0,
        "skipped": 0, "emitted": 0, "field_mbs": 0, "dual_prime_mbs": 0,
        "intra_mbs": 0, "nomc_mbs": 0, "coefficients": 0, "es_bytes": 0,
        "extensions": {}, "legacy_vector_field_anomalies": 0,
    }


def _bump(d: dict, k) -> None:
    d[k] = d.get(k, 0) + 1


def parse_video(es: bytes, max_pictures: int | None = None) -> tuple[array, dict]:
    """Decode a complete video elementary stream (whole GOPs). Returns
    (int16 array of emitted forward horizontal vectors, stats). Raises
    FormatError on syntax violations and ProfileError when a header leaves
    the pinned profile."""
    out = array("h")
    st = new_stats()
    st["es_bytes"] = len(es)
    n = len(es)
    j = es.find(b"\x00\x00\x01")
    if j != 0:
        raise FormatError("video elementary stream does not start with a start code")
    seq = None
    have_ext = False
    pic = None
    cover = []
    mb_width = mb_count = 0

    def close_picture() -> None:
        if pic["fcode"] is None:
            raise FormatError(f"picture {st['pictures']} without picture coding extension")
        cover.sort()
        nxt = 0
        for a, z in cover:
            if a != nxt:
                raise FormatError(f"picture {st['pictures']}: macroblock {nxt} not covered exactly once")
            nxt = z + 1
        if nxt != mb_count:
            raise FormatError(f"picture {st['pictures']}: covers {nxt} of {mb_count} macroblocks")
        st["pictures"] += 1
        st["macroblocks"] += mb_count

    while j >= 0 and j < n:
        code = es[j + 3] if j + 3 < n else None
        if code is None:
            raise FormatError("truncated start code at end of stream")
        nxt = es.find(b"\x00\x00\x01", j + 4)
        end = nxt if nxt >= 0 else n
        body = es[j + 4:end]
        if 0x01 <= code <= 0xAF:
            if pic is None:
                raise FormatError(f"slice outside a picture at ES byte {j}")
            if pic["fcode"] is None:
                raise FormatError("slice before picture coding extension")
            if code > 30:
                raise FormatError(f"slice_vertical_position {code} outside 480-line picture")
            first, last = decode_slice(body, code, pic, out, st)
            cover.append((first, last))
            st["slices"] += 1
        else:
            if pic is not None and code not in (EXTENSION, USER_DATA):
                close_picture()
                pic = None
                if max_pictures is not None and st["pictures"] >= max_pictures:
                    break
            if code == SEQ_HEADER:
                h = _Bits(body[:140])
                hs, vs = h.u(12), h.u(12)
                h.u(4)
                frc = h.u(4)
                brv = h.u(18)
                if h.u(1) != 1:
                    raise FormatError("sequence header marker bit")
                h.u(10)
                h.u(1)
                seq = (hs, vs, frc, brv)
                st["sequence_headers"].add((hs, vs, frc))
                mb_width = (hs + 15) // 16
                mb_count = mb_width * ((vs + 15) // 16)
                have_ext = False
            elif code == EXTENSION:
                if not body:
                    raise FormatError("empty extension")
                ext_id = body[0] >> 4
                _bump(st["extensions"], ext_id)
                h = _Bits(body[:16])
                h.u(4)
                if ext_id == 1:
                    if seq is None:
                        raise FormatError("sequence extension without sequence header")
                    pl = h.u(8)
                    prog = h.u(1)
                    chroma = h.u(2)
                    hext, vext = h.u(2), h.u(2)
                    bre = h.u(12)
                    st["sequence_extensions"].add((pl, prog, chroma, hext, vext))
                    st["bit_rates"].add(((bre << 18) | seq[3]) * 400)
                    have_ext = True
                elif ext_id == 8:
                    if pic is None:
                        raise FormatError("picture coding extension outside a picture")
                    fcode = (h.u(4), h.u(4), h.u(4), h.u(4))
                    h.u(2)  # intra_dc_precision
                    ps = h.u(2)
                    h.u(1)  # top_field_first
                    fpfd = h.u(1)
                    conceal = h.u(1)
                    h.u(1)  # q_scale_type
                    ivf = h.u(1)
                    _bump(st["picture_structure"], ps)
                    _bump(st["frame_pred_frame_dct"], fpfd)
                    _bump(st["intra_vlc_format"], ivf)
                    _bump(st["concealment"], conceal)
                    if ps != 3:
                        raise ProfileError(f"field picture (picture_structure {ps})")
                    if pic["type"] != I_PIC:
                        st["fcodes"].add((pic["type"],) + fcode)
                        if fcode != EXPECTED_FCODES[pic["type"]]:
                            raise ProfileError(f"f_code {fcode} in picture type {pic['type']}")
                    pic.update(fcode=fcode, fpfd=fpfd, conceal=conceal, ivf=ivf)
                elif ext_id in (5, 9, 10):
                    raise ProfileError(f"scalable extension id {ext_id}")
            elif code == PICTURE:
                if seq is None or not have_ext:
                    raise FormatError("picture before sequence header + sequence extension")
                if (seq[0], seq[1], seq[2]) != EXPECTED_SEQ:
                    raise ProfileError(f"sequence header {seq[:3]}")
                if st["sequence_extensions"] != {EXPECTED_SEQ_EXT}:
                    raise ProfileError(f"sequence extension {sorted(st['sequence_extensions'])}")
                if st["bit_rates"] != {EXPECTED_BIT_RATE}:
                    raise ProfileError(f"bit_rate {sorted(st['bit_rates'])}")
                h = _Bits(body[:8])
                h.u(10)
                ptype = h.u(3)
                h.u(16)
                if ptype not in (1, 2, 3):
                    raise FormatError(f"picture_coding_type {ptype}")
                # full_pel_*_vector / *_f_code are MPEG-1 legacy fields: in
                # MPEG-2 they "shall be" 0 / 111 but carry no decoding meaning
                # (the picture coding extension f_codes are used). A deviant
                # value is counted, not fatal; the slices that follow are
                # still parsed bit-exactly.
                if ptype >= 2 and (h.u(1), h.u(3)) != (0, 7):
                    st["legacy_vector_field_anomalies"] += 1
                if ptype == 3 and (h.u(1), h.u(3)) != (0, 7):
                    st["legacy_vector_field_anomalies"] += 1
                st["picture_types"]["IPB"[ptype - 1]] += 1
                pic = {"type": ptype, "fcode": None, "mb_width": mb_width}
                cover = []
            elif code == GOP:
                st["gops"] += 1
            elif code in (SEQ_END, USER_DATA, 0xB4):
                pass
            else:
                raise FormatError(f"unexpected start code 0x{code:02X} in video stream")
        j = nxt
    if pic is not None:
        close_picture()
    return out, st


def decode_file(data: bytes) -> tuple[array, dict]:
    """Decode a complete program-stream file (every packet must be whole)."""
    es, dst = demux_video(data, allow_truncated_tail=False)
    vals, st = parse_video(es)
    st["demux"] = dst
    return vals, st


def decode_head(data: bytes) -> tuple[array, dict]:
    """Decode the complete pictures contained in a leading byte range (head
    probe used by discover.sh / download.sh): the stream is cut at the start
    of the last picture header, so only complete pictures are parsed."""
    es, dst = demux_video(data, allow_truncated_tail=True)
    cut = es.rfind(b"\x00\x00\x01\x00")
    q = es.rfind(b"\x00\x00\x01\x00", 0, cut) if cut > 0 else -1
    if q < 0:
        raise FormatError("no complete picture in head")
    for hdr in (b"\x00\x00\x01\xb3", b"\x00\x00\x01\xb8"):
        x = es.find(hdr, q + 4, cut)  # sequence/GOP header in front of the last picture
        if x >= 0:
            cut = min(cut, x)
    vals, st = parse_video(es[:cut])
    st["demux"] = dst
    return vals, st


def profile_problems(st: dict) -> list[str]:
    bad = []
    if st["sequence_headers"] != {EXPECTED_SEQ}:
        bad.append(f"sequence_header {sorted(st['sequence_headers'])}")
    if st["sequence_extensions"] != {EXPECTED_SEQ_EXT}:
        bad.append(f"sequence_extension {sorted(st['sequence_extensions'])}")
    if st["bit_rates"] != {EXPECTED_BIT_RATE}:
        bad.append(f"bit_rate {sorted(st['bit_rates'])}")
    if set(st["picture_structure"]) != {3}:
        bad.append(f"picture_structure {st['picture_structure']}")
    if st["picture_types"]["P"] == 0 or st["picture_types"]["B"] == 0:
        bad.append(f"picture types {st['picture_types']}")
    return bad


def jsonable(st: dict) -> dict:
    o = {}
    for k, v in st.items():
        if isinstance(v, set):
            o[k] = sorted(list(x) if isinstance(x, tuple) else x for x in v)
        elif isinstance(v, dict):
            o[k] = {str(a): b for a, b in v.items()}
        else:
            o[k] = v
    return o


def main() -> int:
    import json
    import time
    path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "full"
    with open(path, "rb") as fh:
        data = fh.read()
    t = time.time()
    try:
        vals, st = decode_head(data) if mode in ("head", "profile") else decode_file(data)
    except (FormatError, ProfileError) as exc:
        if mode == "profile":
            print(f"{type(exc).__name__}: {exc}")
            return 0
        print(json.dumps({"error": type(exc).__name__, "detail": str(exc)}))
        return 1
    if mode == "profile":
        bad = profile_problems(st)
        print("OK" if not bad else "; ".join(bad))
        return 0
    st = jsonable(st)
    st["seconds"] = round(time.time() - t, 2)
    if vals:
        st["min"], st["max"] = min(vals), max(vals)
        st["zero_fill"] = round(vals.count(0) / len(vals), 4)
    print(json.dumps(st))
    return 0


if __name__ == "__main__":
    sys.exit(main())
