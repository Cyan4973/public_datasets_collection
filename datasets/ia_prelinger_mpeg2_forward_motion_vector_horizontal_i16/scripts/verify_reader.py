#!/usr/bin/env python3
"""Independent re-derivation used by verify.sh.

A second, separately written MPEG-2 reader that shares only the Annex B code
word strings with mpeg2_mv.py (validated there by the Kraft/prefix checks of
selftest.py). Everything else is re-implemented in a different style:

- demux: walks packs and PES packets with its own header arithmetic;
- elementary stream: bytes.split on the start-code prefix;
- slice data: converted to a '0'/'1' text string; VLCs are matched by
  growing the candidate prefix one bit at a time against dicts of code
  strings (no precomputed lookup arrays);
- motion vectors: PMV[r][s][t] kept as nested lists and updated literally
  as in ISO/IEC 13818-2 7.6.3 (frame / field / dual-prime, resets of 7.6.3.4).

It applies the same profile pin and the same emission rule (forward
frame-motion horizontal vector of coded P/B macroblocks) and returns the
value list, or raises Reject (profile) / Broken (syntax).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mpeg2_mv as tables  # noqa: E402  (code strings only)


class Reject(Exception):
    pass


class Broken(Exception):
    pass


def _dct_dict(entries, eob):
    d = {eob: "EOB", tables.DCT_ESCAPE: "ESC"}
    for run, level, code in entries:
        d[code] = (run, level)
    return d


DCT0 = _dct_dict([(0, 1, tables.B14_RUN0_LEVEL1)] + tables.B14, tables.B14_EOB)
DCT1 = _dct_dict(tables.B15, tables.B15_EOB)
MBT = tables.MBTYPE_CODES
ADDR = dict(tables.ADDR_CODES)
ADDR[tables.ADDR_ESCAPE] = "ESC"


class Bits:
    def __init__(self, data: bytes) -> None:
        self.s = bin(int.from_bytes(b"\x01" + data, "big"))[3:]
        self.p = 0

    def get(self, n: int) -> int:
        if n == 0:
            return 0
        if self.p + n > len(self.s):
            raise Broken("read past end of slice")
        v = int(self.s[self.p:self.p + n], 2)
        self.p += n
        return v

    def vlc(self, table: dict, maxlen: int, what: str):
        q = self.p
        for L in range(1, maxlen + 1):
            v = table.get(self.s[q:q + L])
            if v is not None:
                self.p = q + L
                return v
        raise Broken(f"no {what} code at bit {q}")

    def signed(self, n: int) -> int:
        v = self.get(n)
        return v - (1 << n) if v >> (n - 1) else v


def demux(data: bytes) -> bytes:
    i, n, parts = 0, len(data), []
    while i < n:
        if data[i:i + 3] != b"\x00\x00\x01":
            raise Broken(f"no start code at {i}")
        sid = data[i + 3]
        if sid == 0xBA:
            i += 14 + (data[i + 13] & 0x07)
        elif sid == 0xB9:
            i += 4
        else:
            ln = int.from_bytes(data[i + 4:i + 6], "big")
            if i + 6 + ln > n:
                raise Broken("packet past end of file")
            if sid == 0xE0:
                hdr = 3 + data[i + 8]
                parts.append(data[i + 6 + hdr:i + 6 + ln])
            i += 6 + ln
    return b"".join(parts)


def decode(data: bytes) -> list[int]:
    es = demux(data)
    units = es.split(b"\x00\x00\x01")
    if units[0].strip(b"\x00"):
        raise Broken("data before first start code")
    out: list[int] = []
    seq_ok = False
    pic = None
    for u in units[1:]:
        if not u:
            raise Broken("empty unit")
        code, body = u[0], u[1:]
        if code == 0xB3:
            b = Bits(body[:8])
            w, h = b.get(12), b.get(12)
            b.get(4)
            fr = b.get(4)
            brv = b.get(18)
            seq = (w, h, fr, brv)
        elif code == 0xB5:
            b = Bits(body[:10])
            eid = b.get(4)
            if eid == 1:
                pl, prog, chroma, he, ve, bre = b.get(8), b.get(1), b.get(2), b.get(2), b.get(2), b.get(12)
                if (seq[0], seq[1], seq[2]) != (368, 480, 4) or ((bre << 18) | seq[3]) * 400 != 3_500_000 \
                        or (pl, prog, chroma, he, ve) != (0x48, 0, 1, 0, 0):
                    raise Reject("sequence parameters")
                seq_ok = True
            elif eid == 8:
                f = [[b.get(4), b.get(4)], [b.get(4), b.get(4)]]
                b.get(2)
                structure = b.get(2)
                b.get(1)
                fpfd, cmv = b.get(1), b.get(1)
                b.get(1)
                ivf = b.get(1)
                if structure != 3:
                    raise Reject("field picture")
                want = {2: [[7, 5], [15, 15]], 3: [[7, 5], [7, 5]]}
                if pic["type"] in want and f != want[pic["type"]]:
                    raise Reject("f_code")
                pic.update(f=f, fpfd=fpfd, cmv=cmv, ivf=ivf)
            elif eid in (5, 9, 10):
                raise Reject("scalable")
        elif code == 0x00:
            if not seq_ok:
                raise Broken("picture before sequence extension")
            if pic is not None:
                close(pic)
            b = Bits(body[:4])
            b.get(10)
            pic = {"type": b.get(3), "covered": []}
            if pic["type"] not in (1, 2, 3):
                raise Broken("picture_coding_type")
        elif 1 <= code <= 0xAF:
            slice_(Bits(body), code, pic, out)
        elif code in (0xB8, 0xB7, 0xB2):
            if code != 0xB2 and pic is not None:
                close(pic)
                pic = None
        else:
            raise Broken(f"start code {code:#x}")
    if pic is not None:
        close(pic)
    return out


def close(pic: dict) -> None:
    cov = sorted(pic["covered"])
    flat = [a for lo, hi in cov for a in range(lo, hi + 1)]
    if flat != list(range(690)):
        raise Broken("picture coverage")


def slice_(b: Bits, row: int, pic: dict, out: list) -> None:
    ptype, f = pic["type"], pic["f"]
    b.get(5)
    if b.get(1):
        b.get(8)
        while b.get(1):
            b.get(8)
    PMV = [[[0, 0], [0, 0]], [[0, 0], [0, 0]]]

    def zero():
        for r in range(2):
            for s in range(2):
                PMV[r][s] = [0, 0]

    addr = (row - 1) * 23 - 1
    first = None
    while True:
        inc = 0
        while True:
            v = b.vlc(ADDR, 11, "address increment")
            if v == "ESC":
                inc += 33
            else:
                inc += v
                break
        if first is None:
            first = addr + inc
        elif inc > 1 and ptype == 1:
            raise Broken("skipped macroblock in an I picture")
        elif inc > 1 and ptype == 2:
            zero()
        addr += inc
        flags = b.vlc(MBT[ptype], 6, "macroblock_type")
        quant, fwd, bwd, pat, intra = (bool(flags & x) for x in (1, 2, 4, 8, 16))
        motion_type = "frame"
        if (fwd or bwd) and not pic["fpfd"]:
            motion_type = {1: "field", 2: "frame", 3: "dual"}.get(b.get(2))
            if motion_type is None:
                raise Broken("frame_motion_type 0")
        if not pic["fpfd"] and (intra or pat):
            b.get(1)
        if quant:
            b.get(5)
        for s, present in ((0, fwd or (intra and pic["cmv"])), (1, bwd)):
            if not present:
                continue
            count = 2 if motion_type == "field" else 1
            vecs = []
            for r in range(count):
                if motion_type == "field":
                    b.get(1)
                vec = []
                for t in range(2):
                    mc = b.vlc(tables.MOTION_CODES, 10, "motion_code")
                    if mc and b.get(1):
                        mc = -mc
                    fcode = f[s][t]
                    if fcode == 15:
                        raise Broken("f_code 15 used")
                    r_size = fcode - 1
                    res = b.get(r_size) if (r_size and mc) else 0
                    if motion_type == "dual":
                        b.vlc(tables.DMV_CODES, 2, "dmvector")
                    fac = 1 << r_size
                    if fac == 1 or mc == 0:
                        delta = mc
                    else:
                        delta = (abs(mc) - 1) * fac + res + 1
                        if mc < 0:
                            delta = -delta
                    pred = PMV[r][s][t]
                    if motion_type != "frame" and t == 1:
                        pred = PMV[r][s][t] // 2  # DIV: toward minus infinity
                    val = pred + delta
                    if val < -16 * fac:
                        val += 32 * fac
                    if val > 16 * fac - 1:
                        val -= 32 * fac
                    vec.append(val)
                    PMV[r][s][t] = val * 2 if (motion_type != "frame" and t == 1) else val
                vecs.append(vec)
            if count == 1:
                PMV[1][s] = list(PMV[0][s])
            if s == 0 and not intra and motion_type == "frame" and ptype in (2, 3):
                out.append(vecs[0][0])
        if intra and pic["cmv"]:
            if b.get(1) != 1:
                raise Broken("concealment marker")
        if pat:
            cbp = b.vlc(tables.CBP_CODES, 9, "coded_block_pattern")
        else:
            cbp = 63 if intra else 0
        if intra and not pic["cmv"]:
            zero()
        if ptype == 2 and not intra and not fwd:
            zero()
        for i in range(6):
            if not (cbp >> (5 - i)) & 1:
                continue
            if intra:
                size = b.vlc(tables.DC_LUMA_CODES if i < 4 else tables.DC_CHROMA_CODES, 10, "dc size")
                b.get(size)
                table, n = (DCT1 if pic["ivf"] else DCT0), 1
            else:
                table, n = DCT0, 0
                if b.s[b.p] == "1":
                    b.get(2)
                    n = 1
            while True:
                e = b.vlc(table, 16, "dct coefficient")
                if e == "EOB":
                    break
                if e == "ESC":
                    run, level = b.get(6), b.signed(12)
                    if level in (0, -2048):
                        raise Broken("escape level")
                else:
                    run = e[0]
                    b.get(1)
                n += run + 1
                if n > 64:
                    raise Broken("block overflow")
        # next_start_code(): the slice ends when the next 23 bits are zero;
        # everything left must then be zero stuffing.
        if "1" not in b.s[b.p:b.p + 23]:
            if "1" in b.s[b.p:]:
                raise Broken("unconsumed bits at end of slice")
            break
    if (addr // 23) != row - 1 or first is None:
        raise Broken("slice leaves its row")
    pic["covered"].append((first, addr))


def main() -> int:
    vals = decode(Path(sys.argv[1]).read_bytes())
    print(len(vals), min(vals), max(vals))
    return 0


if __name__ == "__main__":
    sys.exit(main())
