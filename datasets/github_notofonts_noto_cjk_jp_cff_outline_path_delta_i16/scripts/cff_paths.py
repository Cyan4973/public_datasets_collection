#!/usr/bin/env python3
"""Decode CFF Type 2 charstring outline path deltas from OpenType/CFF fonts.

Pure standard library. Subcommands:

  selftest           run the interpreter on synthetic charstrings and a
                     synthetic CID-keyed OpenType/CFF font
  check-downloads    validate downloaded fonts + LICENSE files against the pin
  build              decode every pinned font into two raw int16 samples + index
  verify             re-decode every font and check samples, index, stats and
                     manifest totals from the stored int16 values

Two single-component outputs per font, in glyph-id order then charstring
order (after subroutine expansion):

  dx   every horizontal operand of a path-construction operator
  dy   every vertical operand of a path-construction operator

Path-construction operators (Adobe TN5177): rmoveto hmoveto vmoveto rlineto
hlineto vlineto rrcurveto hhcurveto vvcurveto hvcurveto vhcurveto rcurveline
rlinecurve flex hflex hflex1 flex1. Implicit values that the format does not
store (e.g. the zero dy of hlineto, the -dy2 of hflex) are NOT emitted; the
flex depth operand fd of `flex` is not a coordinate and is not emitted.
Advance widths, stem hints, hintmask/cntrmask bytes and subroutine indices
are never emitted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "github_notofonts_noto_cjk_jp_cff_outline_path_delta_i16"
SERIES_DX = "cff_path_dx_i16"
SERIES_DY = "cff_path_dy_i16"
SERIES_IDS = (SERIES_DX, SERIES_DY)
REQUIRED_UPM = 1000
EXPECTED_GLYPHS = 65535
VALUE_LIMIT = 4000          # |operand| above this means a mis-parse
BBOX_MARGIN = 0             # integer outlines: points must lie inside head bbox
MAX_STACK = 48              # CFF1 Type 2 argument stack limit
MAX_CALL_DEPTH = 10         # Type 2 subroutine nesting limit
LICENSE_SHA256 = "6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2"
LICENSE_SIZE = 4301
LICENSE_FILES = ("Sans_LICENSE", "Serif_LICENSE")


class CffError(Exception):
    pass


# ----------------------------------------------------------------------------
# sfnt / CFF container parsing
# ----------------------------------------------------------------------------

def read_tables(data: bytes) -> dict[str, bytes]:
    if len(data) < 12:
        raise CffError("file shorter than sfnt header")
    if data[:4] != b"OTTO":
        raise CffError(f"not an OpenType/CFF sfnt (magic {data[:4]!r})")
    num_tables = struct.unpack_from(">H", data, 4)[0]
    if 12 + 16 * num_tables > len(data):
        raise CffError("table directory truncated")
    tables = {}
    for i in range(num_tables):
        tag, _cs, off, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if off + length > len(data):
            raise CffError(f"table {tag!r} out of bounds")
        tables[tag.decode("latin1")] = data[off:off + length]
    if "CFF " not in tables:
        raise CffError("no 'CFF ' table")
    if "head" not in tables or "maxp" not in tables:
        raise CffError("missing head or maxp table")
    return tables


def head_info(tables: dict[str, bytes]) -> dict:
    head = tables["head"]
    if len(head) < 54:
        raise CffError("head table too short")
    upm = struct.unpack_from(">H", head, 18)[0]
    xmin, ymin, xmax, ymax = struct.unpack_from(">hhhh", head, 36)
    num_glyphs = struct.unpack_from(">H", tables["maxp"], 4)[0]
    return {"upm": upm, "bbox": (xmin, ymin, xmax, ymax), "num_glyphs": num_glyphs}


def read_index(buf: bytes, pos: int) -> tuple[list[bytes], int]:
    """CFF1 INDEX: count(u16) offSize(u8) offsets[count+1] data. Offsets are 1-based."""
    if pos + 2 > len(buf):
        raise CffError("INDEX header out of bounds")
    count = struct.unpack_from(">H", buf, pos)[0]
    if count == 0:
        return [], pos + 2
    off_size = buf[pos + 2]
    if not 1 <= off_size <= 4:
        raise CffError(f"bad INDEX offSize {off_size}")
    p = pos + 3
    if p + (count + 1) * off_size > len(buf):
        raise CffError("INDEX offsets out of bounds")
    offs = [int.from_bytes(buf[p + i * off_size:p + (i + 1) * off_size], "big") for i in range(count + 1)]
    base = p + (count + 1) * off_size - 1
    if offs[0] != 1:
        raise CffError("INDEX first offset != 1")
    for a, b in zip(offs, offs[1:]):
        if b < a:
            raise CffError("INDEX offsets not monotonic")
    end = base + offs[-1]
    if end > len(buf):
        raise CffError("INDEX data out of bounds")
    return [buf[base + offs[i]:base + offs[i + 1]] for i in range(count)], end


_REAL_NIBBLES = "0123456789.EE?-"


def parse_dict(d: bytes) -> dict[int, list]:
    """Top/Font/Private DICT. Escape operators are keyed 1200 + second byte."""
    out: dict[int, list] = {}
    ops: list = []
    i = 0
    n = len(d)
    while i < n:
        b0 = d[i]
        if b0 <= 21:
            if b0 == 12:
                if i + 1 >= n:
                    raise CffError("truncated DICT escape")
                key = 1200 + d[i + 1]
                i += 2
            else:
                key = b0
                i += 1
            out[key] = ops
            ops = []
        elif b0 == 28:
            ops.append(struct.unpack_from(">h", d, i + 1)[0])
            i += 3
        elif b0 == 29:
            ops.append(struct.unpack_from(">i", d, i + 1)[0])
            i += 5
        elif b0 == 30:
            i += 1
            s = ""
            done = False
            while not done:
                if i >= n:
                    raise CffError("truncated DICT real")
                byte = d[i]
                i += 1
                for nib in (byte >> 4, byte & 15):
                    if nib == 15:
                        done = True
                        break
                    if nib == 12:
                        s += "E-"
                    elif nib == 13:
                        raise CffError("reserved real nibble")
                    else:
                        s += _REAL_NIBBLES[nib]
            ops.append(float(s) if s else 0.0)
        elif 32 <= b0 <= 246:
            ops.append(b0 - 139)
            i += 1
        elif 247 <= b0 <= 250:
            ops.append((b0 - 247) * 256 + d[i + 1] + 108)
            i += 2
        elif 251 <= b0 <= 254:
            ops.append(-(b0 - 251) * 256 - d[i + 1] - 108)
            i += 2
        else:
            raise CffError(f"reserved DICT byte {b0}")
    if ops:
        raise CffError("DICT ends with dangling operands")
    return out


def subr_bias(count: int) -> int:
    if count < 1240:
        return 107
    if count < 33900:
        return 1131
    return 32768


def private_subrs(cff: bytes, font_dict: dict[int, list]) -> list[bytes]:
    if 18 not in font_dict:
        raise CffError("font dict without Private")
    size, off = font_dict[18]
    if off + size > len(cff):
        raise CffError("Private DICT out of bounds")
    priv = parse_dict(cff[off:off + size])
    if 19 in priv:
        subrs, _ = read_index(cff, off + priv[19][0])
        return subrs
    return []


def parse_fdselect(cff: bytes, pos: int, num_glyphs: int, num_fds: int) -> bytes:
    fmt = cff[pos]
    if fmt == 0:
        sel = cff[pos + 1:pos + 1 + num_glyphs]
        if len(sel) != num_glyphs:
            raise CffError("FDSelect format 0 truncated")
    elif fmt == 3:
        nranges = struct.unpack_from(">H", cff, pos + 1)[0]
        out = bytearray(num_glyphs)
        p = pos + 3
        prev_first = None
        prev_fd = 0
        for _ in range(nranges):
            first, fd = struct.unpack_from(">HB", cff, p)
            p += 3
            if prev_first is None:
                if first != 0:
                    raise CffError("FDSelect format 3 first range not at gid 0")
            else:
                if first <= prev_first:
                    raise CffError("FDSelect format 3 ranges not increasing")
                out[prev_first:first] = bytes([prev_fd]) * (first - prev_first)
            prev_first, prev_fd = first, fd
        sentinel = struct.unpack_from(">H", cff, p)[0]
        if prev_first is None or sentinel != num_glyphs or sentinel <= prev_first:
            raise CffError("FDSelect format 3 bad sentinel")
        out[prev_first:sentinel] = bytes([prev_fd]) * (sentinel - prev_first)
        sel = bytes(out)
    else:
        raise CffError(f"unsupported FDSelect format {fmt}")
    if sel and max(sel) >= num_fds:
        raise CffError("FDSelect references a missing FD")
    return sel


def parse_cff(cff: bytes) -> dict:
    if len(cff) < 4 or cff[0] != 1:
        raise CffError("not a CFF version 1 table")
    hdr_size = cff[2]
    _names, p = read_index(cff, hdr_size)
    tops, p = read_index(cff, p)
    _strings, p = read_index(cff, p)
    gsubrs, p = read_index(cff, p)
    if len(tops) != 1:
        raise CffError(f"expected 1 Top DICT, got {len(tops)}")
    top = parse_dict(tops[0])
    if top.get(1206, [2])[0] != 2:
        raise CffError("CharstringType is not 2")
    if 17 not in top:
        raise CffError("Top DICT without CharStrings")
    charstrings, _ = read_index(cff, top[17][0])
    num_glyphs = len(charstrings)
    is_cid = 1230 in top
    if is_cid:
        if 1236 not in top or 1237 not in top:
            raise CffError("CID font without FDArray/FDSelect")
        fd_dicts, _ = read_index(cff, top[1236][0])
        fd_subrs = [private_subrs(cff, parse_dict(fd)) for fd in fd_dicts]
        fdsel = parse_fdselect(cff, top[1237][0], num_glyphs, len(fd_dicts))
        fdselect_format = cff[top[1237][0]]
    else:
        fd_subrs = [private_subrs(cff, top)]
        fdsel = bytes(num_glyphs)
        fdselect_format = None
    return {
        "charstrings": charstrings,
        "gsubrs": gsubrs,
        "fd_subrs": fd_subrs,
        "fdselect": fdsel,
        "is_cid": is_cid,
        "fdselect_format": fdselect_format,
    }


# ----------------------------------------------------------------------------
# Type 2 charstring interpreter (path deltas only)
# ----------------------------------------------------------------------------

def _check_bbox(x, y, bbox):
    if x < bbox[0] or x > bbox[2] or y < bbox[1] or y > bbox[3]:
        raise CffError(f"outline point ({x},{y}) outside head bbox {bbox}")


def _drop_width(st: list) -> None:
    """Remove the optional advance-width operand; a fractional width is a failure."""
    if type(st[0]) is not int:
        raise CffError(f"fractional width operand {st[0]}")
    del st[0]


def _count_hint_fractions(st: list, opstats: dict) -> None:
    nf = sum(1 for v in st if type(v) is not int)
    if nf:
        opstats["fraction_in_hints"] = opstats.get("fraction_in_hints", 0) + nf


def run_charstring(code: bytes, gsubrs: list, gbias: int, lsubrs: list, lbias: int,
                   dx: list, dy: list, bbox, opstats: dict) -> None:
    """Interpret one glyph; append horizontal/vertical path operands to dx/dy.

    Raises CffError on any structural problem. The current point starts at
    (0, 0) and is checked against bbox after every path operator.
    """
    st: list = []
    nstems = 0
    width_done = False
    have_point = False
    calls: list = []
    x = y = 0
    pos = 0
    n = len(code)
    ngs = len(gsubrs)
    nls = len(lsubrs)
    dxa = dx.append
    dya = dy.append
    while True:
        if pos >= n:
            raise CffError("charstring/subr ran off its end without return/endchar")
        b0 = code[pos]
        if b0 >= 32:
            if b0 <= 246:
                st.append(b0 - 139)
                pos += 1
            elif b0 <= 250:
                st.append((b0 - 247) * 256 + code[pos + 1] + 108)
                pos += 2
            elif b0 <= 254:
                st.append(-(b0 - 251) * 256 - code[pos + 1] - 108)
                pos += 2
            else:
                if pos + 5 > n:
                    raise CffError("truncated 16.16 operand")
                v = int.from_bytes(code[pos + 1:pos + 5], "big", signed=True)
                if v & 0xFFFF:
                    # kept as float: legal for hints/width, fatal for path ops
                    st.append(v / 65536.0)
                    opstats["fixed_fraction"] = opstats.get("fixed_fraction", 0) + 1
                else:
                    st.append(v >> 16)
                    opstats["fixed_integral"] = opstats.get("fixed_integral", 0) + 1
                pos += 5
            if len(st) > MAX_STACK:
                raise CffError("argument stack overflow")
            continue
        if b0 == 28:
            if pos + 3 > n:
                raise CffError("truncated shortint operand")
            st.append(int.from_bytes(code[pos + 1:pos + 3], "big", signed=True))
            pos += 3
            if len(st) > MAX_STACK:
                raise CffError("argument stack overflow")
            continue
        pos += 1
        # ---------------- subroutines ----------------
        if b0 == 10 or b0 == 29:
            if not st:
                raise CffError("callsubr with empty stack")
            if type(st[-1]) is not int:
                raise CffError("non-integer subroutine index")
            if b0 == 10:
                idx = st.pop() + lbias
                if not 0 <= idx < nls:
                    raise CffError(f"local subr index {idx} out of range")
                sub = lsubrs[idx]
            else:
                idx = st.pop() + gbias
                if not 0 <= idx < ngs:
                    raise CffError(f"global subr index {idx} out of range")
                sub = gsubrs[idx]
            if len(calls) >= MAX_CALL_DEPTH:
                raise CffError("subroutine nesting too deep")
            calls.append((code, pos))
            code, pos, n = sub, 0, len(sub)
            continue
        if b0 == 11:
            if not calls:
                raise CffError("return outside subroutine")
            code, pos = calls.pop()
            n = len(code)
            continue
        k = len(st)
        # ---------------- hints ----------------
        if b0 in (1, 3, 18, 23):
            if k % 2:
                if width_done:
                    raise CffError("odd stem argument count")
                _drop_width(st)
                k -= 1
            width_done = True
            _count_hint_fractions(st, opstats)
            nstems += k // 2
            st.clear()
            continue
        if b0 == 19 or b0 == 20:
            if k:
                if k % 2:
                    if width_done:
                        raise CffError("odd implicit vstem argument count")
                    _drop_width(st)
                    k -= 1
                _count_hint_fractions(st, opstats)
                nstems += k // 2
                st.clear()
            width_done = True
            nbytes = (nstems + 7) // 8
            if nbytes == 0:
                raise CffError("hintmask with no stems")
            if pos + nbytes > n:
                raise CffError("hintmask bytes run off the charstring")
            pos += nbytes
            opstats["masks"] = opstats.get("masks", 0) + 1
            continue
        # ---------------- moveto ----------------
        if b0 == 21:
            if not width_done and k == 3:
                _drop_width(st)
                k = 2
            width_done = True
            if k != 2:
                raise CffError(f"rmoveto with {k} args")
            a, b = st
            if type(a) is not int or type(b) is not int:
                raise CffError(f"fractional rmoveto operand {a} {b}")
            if not (-VALUE_LIMIT <= a <= VALUE_LIMIT and -VALUE_LIMIT <= b <= VALUE_LIMIT):
                raise CffError(f"rmoveto operand outside +/-{VALUE_LIMIT}")
            dxa(a); dya(b)
            x += a; y += b
            have_point = True
            st.clear()
            _check_bbox(x, y, bbox)
            continue
        if b0 == 22 or b0 == 4:
            if not width_done and k == 2:
                _drop_width(st)
                k = 1
            width_done = True
            if k != 1:
                raise CffError(f"h/vmoveto with {k} args")
            a = st[0]
            if type(a) is not int:
                raise CffError(f"fractional h/vmoveto operand {a}")
            if not -VALUE_LIMIT <= a <= VALUE_LIMIT:
                raise CffError(f"h/vmoveto operand outside +/-{VALUE_LIMIT}")
            if b0 == 22:
                dxa(a); x += a
            else:
                dya(a); y += a
            have_point = True
            st.clear()
            _check_bbox(x, y, bbox)
            continue
        # ---------------- endchar ----------------
        if b0 == 14:
            if not width_done and k in (1, 5):
                _drop_width(st)
                k -= 1
            if k == 4:
                raise CffError("endchar seac (accented-character) form not supported")
            if k:
                raise CffError(f"endchar with {k} args")
            return
        # ---------------- path construction ----------------
        if b0 in (5, 6, 7, 8, 24, 25, 26, 27, 30, 31) or b0 == 12:
            if b0 == 12:
                if pos >= n:
                    raise CffError("truncated escape operator")
                b1 = code[pos]
                pos += 1
                if b1 == 0:          # dotsection (deprecated, ignored)
                    st.clear()
                    continue
                if b1 not in (34, 35, 36, 37):
                    raise CffError(f"unsupported escape operator 12 {b1}")
                b0 = 1200 + b1
            if not have_point:
                raise CffError("path operator before first moveto")
            for v in st:
                if type(v) is not int:
                    raise CffError(f"fractional path operand {v}")
                if v > VALUE_LIMIT or v < -VALUE_LIMIT:
                    raise CffError(f"path operand {v} outside +/-{VALUE_LIMIT}")
            if b0 == 5:                                   # rlineto
                if k < 2 or k % 2:
                    raise CffError(f"rlineto with {k} args")
                for i in range(0, k, 2):
                    a = st[i]; b = st[i + 1]
                    dxa(a); dya(b); x += a; y += b
            elif b0 == 6 or b0 == 7:                      # hlineto / vlineto
                if k < 1:
                    raise CffError("h/vlineto without args")
                horiz = b0 == 6
                for v in st:
                    if horiz:
                        dxa(v); x += v
                    else:
                        dya(v); y += v
                    horiz = not horiz
            elif b0 == 8:                                 # rrcurveto
                if k < 6 or k % 6:
                    raise CffError(f"rrcurveto with {k} args")
                for v0, v1 in zip(st[0::2], st[1::2]):
                    dxa(v0); dya(v1); x += v0; y += v1
            elif b0 == 27:                                # hhcurveto: dy1? {dxa dxb dyb dxc}+
                i = 0
                if k % 4 == 1:
                    dya(st[0]); y += st[0]; i = 1
                elif k % 4:
                    raise CffError(f"hhcurveto with {k} args")
                if k - i < 4:
                    raise CffError(f"hhcurveto with {k} args")
                while i < k:
                    a, b, c, d = st[i:i + 4]
                    dxa(a); dxa(b); dya(c); dxa(d)
                    x += a + b + d; y += c
                    i += 4
            elif b0 == 26:                                # vvcurveto: dx1? {dya dxb dyb dyc}+
                i = 0
                if k % 4 == 1:
                    dxa(st[0]); x += st[0]; i = 1
                elif k % 4:
                    raise CffError(f"vvcurveto with {k} args")
                if k - i < 4:
                    raise CffError(f"vvcurveto with {k} args")
                while i < k:
                    a, b, c, d = st[i:i + 4]
                    dya(a); dxa(b); dya(c); dya(d)
                    x += b; y += a + c + d
                    i += 4
            elif b0 == 31 or b0 == 30:                    # hvcurveto / vhcurveto
                if k < 4 or k % 4 > 1:
                    raise CffError(f"hv/vhcurveto with {k} args")
                horiz = b0 == 31
                i = 0
                while i < k:
                    a, b, c, d = st[i:i + 4]
                    extra = (k - i) == 5
                    if horiz:        # dxa, dxb dyb, dyc [dxc]
                        dxa(a); dxa(b); dya(c); dya(d)
                        x += a + b; y += c + d
                        if extra:
                            e = st[i + 4]; dxa(e); x += e
                    else:            # dya, dxb dyb, dxc [dyc]
                        dya(a); dxa(b); dya(c); dxa(d)
                        y += a + c; x += b + d
                        if extra:
                            e = st[i + 4]; dya(e); y += e
                    i += 5 if extra else 4
                    horiz = not horiz
            elif b0 == 24:                                # rcurveline: {6}+ dxd dyd
                if k < 8 or (k - 2) % 6:
                    raise CffError(f"rcurveline with {k} args")
                for v0, v1 in zip(st[0::2], st[1::2]):
                    dxa(v0); dya(v1); x += v0; y += v1
            elif b0 == 25:                                # rlinecurve: {2}+ dxb dyb dxc dyc dxd dyd
                if k < 8 or k % 2:
                    raise CffError(f"rlinecurve with {k} args")
                for v0, v1 in zip(st[0::2], st[1::2]):
                    dxa(v0); dya(v1); x += v0; y += v1
            elif b0 == 1235:                              # flex: 12 coords + fd
                if k != 13:
                    raise CffError(f"flex with {k} args")
                for v0, v1 in zip(st[0:12:2], st[1:12:2]):
                    dxa(v0); dya(v1); x += v0; y += v1
                opstats["flex"] = opstats.get("flex", 0) + 1
            elif b0 == 1234:                              # hflex: dx1 dx2 dy2 dx3 dx4 dx5 dx6
                if k != 7:
                    raise CffError(f"hflex with {k} args")
                a1, a2, b2, a3, a4, a5, a6 = st
                dxa(a1); dxa(a2); dya(b2); dxa(a3); dxa(a4); dxa(a5); dxa(a6)
                x += a1 + a2 + a3 + a4 + a5 + a6      # dy5 = -dy2 implicit: y returns
                opstats["hflex"] = opstats.get("hflex", 0) + 1
            elif b0 == 1236:                              # hflex1: dx1 dy1 dx2 dy2 dx3 dx4 dx5 dy5 dx6
                if k != 9:
                    raise CffError(f"hflex1 with {k} args")
                a1, b1_, a2, b2, a3, a4, a5, b5, a6 = st
                dxa(a1); dya(b1_); dxa(a2); dya(b2); dxa(a3); dxa(a4); dxa(a5); dya(b5); dxa(a6)
                x += a1 + a2 + a3 + a4 + a5 + a6      # dy6 implicit: y returns
                opstats["hflex1"] = opstats.get("hflex1", 0) + 1
            elif b0 == 1237:                              # flex1: dx1 dy1 .. dx5 dy5 d6
                if k != 11:
                    raise CffError(f"flex1 with {k} args")
                sdx = st[0] + st[2] + st[4] + st[6] + st[8]
                sdy = st[1] + st[3] + st[5] + st[7] + st[9]
                for v0, v1 in zip(st[0:10:2], st[1:10:2]):
                    dxa(v0); dya(v1)
                d6 = st[10]
                if abs(sdx) > abs(sdy):
                    dxa(d6); x += sdx + d6          # dy6 = -sdy: y returns
                else:
                    dya(d6); y += sdy + d6          # dx6 = -sdx: x returns
                opstats["flex1"] = opstats.get("flex1", 0) + 1
            st.clear()
            _check_bbox(x, y, bbox)
            continue
        raise CffError(f"unsupported/reserved operator {b0}")


def decode_font(data: bytes) -> tuple[array, array, dict]:
    """Return (dx int16 array, dy int16 array, stats) for one OpenType/CFF font."""
    tables = read_tables(data)
    info = head_info(tables)
    if info["upm"] != REQUIRED_UPM:
        raise CffError(f"unitsPerEm {info['upm']} != {REQUIRED_UPM}")
    cff = parse_cff(tables["CFF "])
    charstrings = cff["charstrings"]
    if len(charstrings) != info["num_glyphs"]:
        raise CffError("CharStrings count != maxp numGlyphs")
    gsubrs = cff["gsubrs"]
    gbias = subr_bias(len(gsubrs))
    fd_subrs = cff["fd_subrs"]
    fd_bias = [subr_bias(len(s)) for s in fd_subrs]
    fdsel = cff["fdselect"]
    bbox = info["bbox"]
    dx: list = []
    dy: list = []
    opstats: dict = {}
    failures = 0
    empty = 0
    first_error = None
    for gid, code in enumerate(charstrings):
        fd = fdsel[gid]
        nx, ny = len(dx), len(dy)
        try:
            run_charstring(code, gsubrs, gbias, fd_subrs[fd], fd_bias[fd], dx, dy, bbox, opstats)
        except (CffError, IndexError, ValueError) as exc:
            failures += 1
            del dx[nx:], dy[ny:]
            if first_error is None:
                first_error = f"gid {gid}: {exc}"
            continue
        if len(dx) == nx and len(dy) == ny:
            empty += 1
    out_x = array("h", dx)
    out_y = array("h", dy)
    stats = {
        "glyphs": len(charstrings),
        "glyph_failures": failures,
        "first_error": first_error,
        "empty_glyphs": empty,
        "fds": len(fd_subrs),
        "global_subrs": len(gsubrs),
        "local_subrs_total": sum(len(s) for s in fd_subrs),
        "fdselect_format": cff["fdselect_format"],
        "is_cid": cff["is_cid"],
        "upm": info["upm"],
        "head_bbox": list(bbox),
        "ops": dict(sorted(opstats.items())),
    }
    return out_x, out_y, stats


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array(values.typecode, values)
        values.byteswap()
    return values.tobytes()


def from_le_bytes(raw: bytes) -> array:
    if len(raw) % 2:
        raise CffError("odd byte count in int16 sample")
    a = array("h")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def value_stats(values: array) -> dict:
    n = len(values)
    if n == 0:
        return {"count": 0}
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    top_v, top_c = max(counts.items(), key=lambda kv: kv[1])
    return {
        "count": n,
        "min": min(values),
        "max": max(values),
        "distinct": len(counts),
        "zeros": counts.get(0, 0),
        "mode": top_v,
        "mode_fraction": round(top_c / n, 6),
        "outside_int8": sum(c for v, c in counts.items() if v < -128 or v > 127),
    }


# ----------------------------------------------------------------------------
# selftest: synthetic charstrings with known answers
# ----------------------------------------------------------------------------

def _enc_num(v: int) -> bytes:
    if -107 <= v <= 107:
        return bytes([v + 139])
    if 108 <= v <= 1131:
        v -= 108
        return bytes([247 + (v >> 8), v & 0xFF])
    if -1131 <= v <= -108:
        v = -v - 108
        return bytes([251 + (v >> 8), v & 0xFF])
    if -32768 <= v <= 32767:
        return b"\x1c" + struct.pack(">h", v)
    raise ValueError(v)


def _enc_fixed(v: float) -> bytes:
    return b"\xff" + struct.pack(">i", int(round(v * 65536)))


def _cs(*items) -> bytes:
    """items: ints are operands, ('op', code) or ('esc', code) are operators, bytes raw."""
    out = bytearray()
    for it in items:
        if isinstance(it, int):
            out += _enc_num(it)
        elif isinstance(it, bytes):
            out += it
        elif it[0] == "op":
            out.append(it[1])
        elif it[0] == "esc":
            out += bytes([12, it[1]])
        else:
            raise ValueError(it)
    return bytes(out)


OP = {name: ("op", code) for name, code in [
    ("hstem", 1), ("vstem", 3), ("vmoveto", 4), ("rlineto", 5), ("hlineto", 6), ("vlineto", 7),
    ("rrcurveto", 8), ("callsubr", 10), ("return", 11), ("endchar", 14), ("hstemhm", 18),
    ("hintmask", 19), ("cntrmask", 20), ("rmoveto", 21), ("hmoveto", 22), ("vstemhm", 23),
    ("rcurveline", 24), ("rlinecurve", 25), ("vvcurveto", 26), ("hhcurveto", 27),
    ("callgsubr", 29), ("vhcurveto", 30), ("hvcurveto", 31)]}
ESC = {"hflex": ("esc", 34), "flex": ("esc", 35), "hflex1": ("esc", 36), "flex1": ("esc", 37)}
BIG_BBOX = (-5000, -5000, 5000, 5000)


def _run(code: bytes, gsubrs=(), lsubrs=(), bbox=BIG_BBOX):
    dx: list = []
    dy: list = []
    run_charstring(code, list(gsubrs), subr_bias(len(gsubrs)), list(lsubrs), subr_bias(len(lsubrs)),
                   dx, dy, bbox, {})
    return dx, dy


def _expect_fail(code: bytes, why: str, **kw) -> None:
    try:
        _run(code, **kw)
    except (CffError, IndexError):
        return
    raise AssertionError(f"selftest: expected failure ({why})")


def _check(name: str, got, want) -> None:
    if got != want:
        raise AssertionError(f"selftest {name}: got {got}, want {want}")


def _build_index(items: list[bytes], off_size: int = 2) -> bytes:
    if not items:
        return b"\x00\x00"
    offs = [1]
    for it in items:
        offs.append(offs[-1] + len(it))
    out = struct.pack(">HB", len(items), off_size)
    for o in offs:
        out += o.to_bytes(off_size, "big")
    return out + b"".join(items)


def _dict_int(v: int) -> bytes:
    return b"\x1d" + struct.pack(">i", v)


def _build_cid_font(charstrings: list[bytes], gsubrs: list[bytes], fd_local: list[list[bytes]],
                    fdselect_fmt: int, fd_of_gid: list[int], bbox=(-1000, -1000, 2000, 2000)) -> bytes:
    """Synthetic OTTO font with a CID-keyed CFF (fixed-width int32 DICT offsets)."""
    num_fds = len(fd_local)
    header = bytes([1, 0, 4, 4])
    name_idx = _build_index([b"Synthetic"])
    string_idx = _build_index([b"Adobe", b"Identity"])
    gsubr_idx = _build_index(gsubrs)

    def top_dict(cs_off, fda_off, fds_off):
        return (_dict_int(391) + _dict_int(392) + _dict_int(0) + bytes([12, 30])
                + _dict_int(cs_off) + bytes([17])
                + _dict_int(fda_off) + bytes([12, 36])
                + _dict_int(fds_off) + bytes([12, 37]))

    top_len = len(top_dict(0, 0, 0))
    top_idx_len = len(_build_index([b"\x00" * top_len]))
    base = len(header) + len(name_idx) + top_idx_len + len(string_idx) + len(gsubr_idx)
    body = bytearray()
    cs_off = base + len(body)
    body += _build_index(charstrings)
    if fdselect_fmt == 0:
        fdsel = bytes([0]) + bytes(fd_of_gid)
    else:
        ranges = []
        for gid, fd in enumerate(fd_of_gid):
            if not ranges or ranges[-1][1] != fd:
                ranges.append((gid, fd))
        fdsel = bytes([3]) + struct.pack(">H", len(ranges))
        for first, fd in ranges:
            fdsel += struct.pack(">HB", first, fd)
        fdsel += struct.pack(">H", len(fd_of_gid))
    fds_off = base + len(body)
    body += fdsel
    # Private DICTs with Subrs right after each Private DICT
    priv_locs = []
    for subrs in fd_local:
        priv_len = len(_dict_int(0) + bytes([19])) if subrs else 0
        priv_off = base + len(body)
        if subrs:
            body += _dict_int(priv_len) + bytes([19])
            body += _build_index(subrs)
        priv_locs.append((priv_len, priv_off))
    fd_dicts = [_dict_int(sz) + _dict_int(off) + bytes([18]) for sz, off in priv_locs]
    fda_off = base + len(body)
    body += _build_index(fd_dicts)
    top_idx = _build_index([top_dict(cs_off, fda_off, fds_off)])
    assert len(top_idx) == top_idx_len
    cff = header + name_idx + top_idx + string_idx + gsubr_idx + bytes(body)
    head = bytearray(54)
    struct.pack_into(">H", head, 18, REQUIRED_UPM)
    struct.pack_into(">hhhh", head, 36, *bbox)
    maxp = struct.pack(">IH", 0x5000, len(charstrings))
    tables = sorted([(b"CFF ", cff), (b"head", bytes(head)), (b"maxp", maxp)])
    out = bytearray(b"OTTO" + struct.pack(">HHHH", len(tables), 0, 0, 0))
    off = 12 + 16 * len(tables)
    blobs = b""
    for tag, blob in tables:
        out += struct.pack(">4sIII", tag, 0, off + len(blobs), len(blob))
        blobs += blob + b"\x00" * (-len(blob) % 4)
    return bytes(out) + blobs


def selftest() -> None:
    O, E = OP, ESC
    # operand encodings, width on rmoveto, endchar
    dx, dy = _run(_cs(500, 10, 20, O["rmoveto"], 108, -108, 1131, -1131, O["rlineto"],
                      1500, -1500, O["rlineto"], O["endchar"]))
    _check("encodings", (dx, dy), ([10, 108, 1131, 1500], [20, -108, -1131, -1500]))
    # 16.16 fixed with zero fraction accepted; nonzero fraction rejected
    dx, dy = _run(_cs(_enc_fixed(12.0), 7, O["rmoveto"], O["endchar"]))
    _check("fixed", (dx, dy), ([12], [7]))
    _expect_fail(_cs(_enc_fixed(12.5), 7, O["rmoveto"], O["endchar"]), "fixed fraction in moveto")
    _expect_fail(_cs(0, 0, O["rmoveto"], _enc_fixed(3.5), 2, O["rlineto"], O["endchar"]),
                 "fixed fraction in path op")
    _expect_fail(_cs(0, 0, O["rmoveto"], _enc_fixed(-106.5), O["callsubr"], O["endchar"]),
                 "fixed fraction as subr index", lsubrs=[_cs(O["return"])] * 2)
    # fractional stem hints (half-unit edges) and fractional widths are legal and dropped
    st_counter: dict = {}
    dx, dy = [], []
    _expect_fail(_cs(_enc_fixed(600.5), 10, 20, O["rmoveto"], O["endchar"]), "fractional width")
    run_charstring(_cs(600, _enc_fixed(10.5), _enc_fixed(69.5), O["hstemhm"],
                       5, _enc_fixed(40.5), O["hintmask"], b"\xc0", 8, 9, O["rmoveto"], O["endchar"]),
                   [], 107, [], 107, dx, dy, BIG_BBOX, st_counter)
    _check("fractional hints", (dx, dy, st_counter.get("fraction_in_hints")), ([8], [9], 3))
    # width on hmoveto / vmoveto / endchar / stems
    _check("hmoveto width", _run(_cs(600, 30, O["hmoveto"], O["endchar"])), ([30], []))
    _check("vmoveto width", _run(_cs(600, -30, O["vmoveto"], O["endchar"])), ([], [-30]))
    _check("endchar width", _run(_cs(600, O["endchar"])), ([], []))
    _check("empty", _run(_cs(O["endchar"])), ([], []))
    _check("stem width", _run(_cs(600, 0, 50, O["hstem"], 5, 5, O["rmoveto"], O["endchar"])), ([5], [5]))
    # no width after first stack-clearing op: a later odd stem count is an error
    _expect_fail(_cs(0, 50, O["hstem"], 1, 2, 3, O["vstem"], O["endchar"]), "odd stems after width")
    # hlineto / vlineto alternation, odd and even
    _check("hlineto", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, O["hlineto"], 4, 5, 6, 7, O["vlineto"],
                               O["endchar"])), ([0, 1, 3, 5, 7], [0, 2, 4, 6]))
    # rrcurveto
    _check("rrcurveto", _run(_cs(1, 1, O["rmoveto"], 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12,
                                 O["rrcurveto"], O["endchar"])),
           ([1, 1, 3, 5, 7, 9, 11], [1, 2, 4, 6, 8, 10, 12]))
    # hhcurveto with and without dy1
    _check("hhcurveto odd", _run(_cs(0, 0, O["rmoveto"], 9, 1, 2, 3, 4, 5, 6, 7, 8, O["hhcurveto"],
                                     O["endchar"])), ([0, 1, 2, 4, 5, 6, 8], [0, 9, 3, 7]))
    _check("hhcurveto even", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, O["hhcurveto"], O["endchar"])),
           ([0, 1, 2, 4], [0, 3]))
    # vvcurveto with and without dx1
    _check("vvcurveto odd", _run(_cs(0, 0, O["rmoveto"], 9, 1, 2, 3, 4, O["vvcurveto"], O["endchar"])),
           ([0, 9, 2], [0, 1, 3, 4]))
    _check("vvcurveto even", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, 6, 7, 8, O["vvcurveto"],
                                      O["endchar"])), ([0, 2, 6], [0, 1, 3, 4, 5, 7, 8]))
    # hvcurveto: 4, 5, 8, 9 args ; vhcurveto: 4, 5, 8, 9 args
    _check("hvcurveto 4", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, O["hvcurveto"], O["endchar"])),
           ([0, 1, 2], [0, 3, 4]))
    _check("hvcurveto 5", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, O["hvcurveto"], O["endchar"])),
           ([0, 1, 2, 5], [0, 3, 4]))
    _check("hvcurveto 8", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, 6, 7, 8, O["hvcurveto"],
                                   O["endchar"])), ([0, 1, 2, 6, 8], [0, 3, 4, 5, 7]))
    _check("hvcurveto 9", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, 6, 7, 8, 9, O["hvcurveto"],
                                   O["endchar"])), ([0, 1, 2, 6, 8], [0, 3, 4, 5, 7, 9]))
    _check("vhcurveto 5", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, O["vhcurveto"], O["endchar"])),
           ([0, 2, 4], [0, 1, 3, 5]))
    _check("vhcurveto 9", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, 6, 7, 8, 9, O["vhcurveto"],
                                   O["endchar"])), ([0, 2, 4, 5, 6, 9], [0, 1, 3, 7, 8]))
    _check("vhcurveto 12", _run(_cs(0, 0, O["rmoveto"], *range(1, 13), O["vhcurveto"], O["endchar"])),
           ([0, 2, 4, 5, 6, 10, 12], [0, 1, 3, 7, 8, 9, 11]))
    _expect_fail(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, 6, O["hvcurveto"], O["endchar"]), "hvcurveto 6")
    # rcurveline / rlinecurve
    _check("rcurveline", _run(_cs(0, 0, O["rmoveto"], *range(1, 9), O["rcurveline"], O["endchar"])),
           ([0, 1, 3, 5, 7], [0, 2, 4, 6, 8]))
    _check("rlinecurve", _run(_cs(0, 0, O["rmoveto"], *range(1, 11), O["rlinecurve"], O["endchar"])),
           ([0, 1, 3, 5, 7, 9], [0, 2, 4, 6, 8, 10]))
    # flex family
    _check("flex", _run(_cs(0, 0, O["rmoveto"], *range(1, 13), 50, E["flex"], O["endchar"])),
           ([0, 1, 3, 5, 7, 9, 11], [0, 2, 4, 6, 8, 10, 12]))
    _check("hflex", _run(_cs(0, 0, O["rmoveto"], 1, 2, 3, 4, 5, 6, 7, E["hflex"], O["endchar"])),
           ([0, 1, 2, 4, 5, 6, 7], [0, 3]))
    _check("hflex1", _run(_cs(0, 0, O["rmoveto"], *range(1, 10), E["hflex1"], O["endchar"])),
           ([0, 1, 3, 5, 6, 7, 9], [0, 2, 4, 8]))
    # flex1 horizontal (|sum dx| > |sum dy|): d6 is dx
    _check("flex1 h", _run(_cs(0, 0, O["rmoveto"], 10, 1, 10, 1, 10, 1, 10, -1, 10, -1, 10, E["flex1"],
                               O["endchar"])), ([0, 10, 10, 10, 10, 10, 10], [0, 1, 1, 1, -1, -1]))
    # flex1 vertical: d6 is dy
    _check("flex1 v", _run(_cs(0, 0, O["rmoveto"], 1, 10, 1, 10, 1, 10, -1, 10, -1, 10, 10, E["flex1"],
                               O["endchar"])), ([0, 1, 1, 1, -1, -1], [0, 10, 10, 10, 10, 10, 10]))
    # hintmask: implicit vstem counting and mask-byte skipping
    # 3 hstems + 7 implicit vstems = 10 stems -> 2 mask bytes; mask bytes chosen to look like ops
    code = _cs(0, 10, 20, 10, 40, 10, O["hstemhm"], *([5, 5] * 7), O["hintmask"], b"\x0e\x15",
               30, 40, O["rmoveto"], O["cntrmask"], b"\x0e\x15", 1, 2, O["rlineto"], O["endchar"])
    _check("hintmask implicit vstem", _run(code), ([30, 1], [40, 2]))
    # width + implicit vstem: odd count before first hintmask -> width dropped
    code = _cs(777, 0, 10, 0, 10, O["hintmask"], b"\x80", 3, 4, O["rmoveto"], O["endchar"])
    _check("hintmask width", _run(code), ([3], [4]))
    # 8 stems -> exactly one mask byte; 9 stems -> two
    code = _cs(*([0, 5] * 8), O["vstemhm"], O["hintmask"], b"\xff", 1, 1, O["rmoveto"], O["endchar"])
    _check("8 stems", _run(code), ([1], [1]))
    code = _cs(*([0, 5] * 9), O["vstemhm"], O["hintmask"], b"\xff\x80", 1, 1, O["rmoveto"], O["endchar"])
    _check("9 stems", _run(code), ([1], [1]))
    # local / global subroutines with bias 107 (small), 1131 (>=1240) and 32768 (>=33900)
    lsub = [_cs(5, 6, O["rlineto"], O["return"])]
    gsub = [_cs(7, O["hlineto"], O["return"])]
    code = _cs(0, 0, O["rmoveto"], -107, O["callsubr"], -107, O["callgsubr"], O["endchar"])
    _check("subrs bias 107", _run(code, gsubrs=gsub, lsubrs=lsub), ([0, 5, 7], [0, 6]))
    big = [_cs(O["return"])] * 1240
    big2 = list(big)
    big2[5] = _cs(1, 2, O["rlineto"], O["return"])
    code = _cs(0, 0, O["rmoveto"], 5 - 1131, O["callsubr"], O["endchar"])
    _check("subrs bias 1131", _run(code, lsubrs=big2), ([0, 1], [0, 2]))
    huge = [_cs(O["return"])] * 33900
    huge[7232] = _cs(3, 4, O["rlineto"], O["return"])
    code = _cs(0, 0, O["rmoveto"], 7232 - 32768, O["callgsubr"], O["endchar"])
    _check("subrs bias 32768", _run(code, gsubrs=huge), ([0, 3], [0, 4]))
    # nested subr with endchar inside a subroutine, and hintmask inside a subr
    lsub = [_cs(1, 1, O["rlineto"], -106, O["callsubr"], O["return"]), _cs(2, O["vlineto"], O["endchar"])]
    _check("nested endchar", _run(_cs(0, 0, O["rmoveto"], -107, O["callsubr"]), lsubrs=lsub),
           ([0, 1], [0, 1, 2]))
    # structural failures
    _expect_fail(_cs(1, 2, O["rlineto"], O["endchar"]), "path before moveto")
    _expect_fail(_cs(0, 0, O["rmoveto"], 1, 2, 3, O["rlineto"], O["endchar"]), "odd rlineto")
    _expect_fail(_cs(0, 0, O["rmoveto"], 1, 2), "no endchar")
    _expect_fail(_cs(0, 0, O["rmoveto"], 4100, O["hlineto"], O["endchar"]), "value limit")
    _expect_fail(_cs(0, 0, O["rmoveto"], 900, O["hlineto"], O["endchar"]), "bbox",
                 bbox=(-100, -100, 800, 800))
    _expect_fail(_cs(0, 0, O["rmoveto"], 1, 2, ("esc", 24), O["endchar"]), "arithmetic op")
    _expect_fail(_cs(0, 0, O["rmoveto"], 5, O["callsubr"], O["endchar"]), "subr out of range")
    _expect_fail(_cs(0, 0, O["rmoveto"], O["hintmask"], b"\x00", O["endchar"]), "mask without stems")

    # whole-font path: CID-keyed CFF, FDSelect formats 0 and 3, per-FD local subrs
    lsub_fd0 = [_cs(10, 20, O["rlineto"], O["return"])]
    lsub_fd1 = [_cs(-5, O["vlineto"], O["return"])]
    gsubrs = [_cs(3, 3, O["rmoveto"], O["return"])]
    css = [
        _cs(O["endchar"]),
        _cs(500, -107, O["callgsubr"], -107, O["callsubr"], O["endchar"]),
        _cs(-107, O["callgsubr"], -107, O["callsubr"], O["endchar"]),
        _cs(-107, O["callgsubr"], -107, O["callsubr"], 1, 2, 3, 4, 5, 6, O["rrcurveto"], O["endchar"]),
    ]
    fd_of_gid = [0, 0, 1, 1]
    want_x = [3, 10, 3, 3, 1, 3, 5]
    want_y = [3, 20, 3, -5, 3, -5, 2, 4, 6]
    for fmt in (0, 3):
        font = _build_cid_font(css, gsubrs, [lsub_fd0, lsub_fd1], fmt, fd_of_gid)
        xs, ys, st = decode_font(font)
        _check(f"font fdselect{fmt} dx", list(xs), want_x)
        _check(f"font fdselect{fmt} dy", list(ys), want_y)
        _check(f"font fdselect{fmt} stats", (st["glyphs"], st["glyph_failures"], st["empty_glyphs"],
                                             st["fds"], st["fdselect_format"]), (4, 0, 1, 2, fmt))
        back = from_le_bytes(to_le_bytes(xs))
        _check("le roundtrip", list(back), want_x)
    # a broken glyph is counted as a failure (and the build rejects any failure)
    css_bad = css[:3] + [_cs(-107, O["callgsubr"], 1, 2, 3, O["rlineto"], O["endchar"])]
    _, _, st = decode_font(_build_cid_font(css_bad, gsubrs, [lsub_fd0, lsub_fd1], 3, fd_of_gid))
    _check("font failure counted", st["glyph_failures"], 1)
    print("selftest ok")


# ----------------------------------------------------------------------------
# pinned inputs
# ----------------------------------------------------------------------------

def load_pinned(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
    return rows


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def check_font_file(path: Path, rec: dict) -> bytes:
    data = path.read_bytes()
    if len(data) != rec["size_bytes"]:
        raise CffError(f"size {len(data)} != {rec['size_bytes']}")
    if hashlib.sha256(data).hexdigest() != rec["sha256"]:
        raise CffError("sha256 mismatch")
    if git_blob_sha1(data) != rec["git_blob_sha1"]:
        raise CffError("git blob sha1 mismatch")
    tables = read_tables(data)          # checks OTTO magic and 'CFF ' table
    if head_info(tables)["upm"] != REQUIRED_UPM:
        raise CffError("unitsPerEm != 1000")
    return data


def cmd_check_downloads(args: argparse.Namespace) -> None:
    pinned = load_pinned(Path(args.fonts_tsv))
    dl = Path(args.download_dir)
    bad = []
    sums = []
    for rec in pinned:
        p = dl / rec["local_name"]
        try:
            if not p.is_file():
                raise CffError("missing")
            check_font_file(p, rec)
            sums.append(f"{rec['sha256']}  {rec['local_name']}")
        except CffError as exc:
            bad.append(f"{rec['local_name']}: {exc}")
            if p.is_file() and args.delete_invalid:
                p.unlink()
    for name in LICENSE_FILES:
        p = dl / name
        if not p.is_file():
            bad.append(f"{name}: missing")
            continue
        data = p.read_bytes()
        text = data.decode("utf-8", "replace")
        if (len(data) != LICENSE_SIZE or hashlib.sha256(data).hexdigest() != LICENSE_SHA256
                or "SIL Open Font License" not in text or "Version 1.1" not in text):
            bad.append(f"{name}: not the pinned SIL OFL 1.1 text")
            if args.delete_invalid:
                p.unlink()
            continue
        sums.append(f"{LICENSE_SHA256}  {name}")
    if bad:
        for b in bad:
            print("INVALID", b, file=sys.stderr)
        raise SystemExit(f"{len(bad)} invalid or missing downloads")
    (dl / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")
    print(f"downloads ok: {len(pinned)} fonts + {len(LICENSE_FILES)} license files")


# ----------------------------------------------------------------------------
# build / verify
# ----------------------------------------------------------------------------

def sample_name(rec: dict) -> str:
    return rec["local_name"][:-4] + ".i16le.bin"


def _decode_job(job: tuple[str, dict]) -> tuple[dict, bytes, bytes, dict]:
    path, rec = job
    data = check_font_file(Path(path), rec)
    xs, ys, st = decode_font(data)
    return rec, to_le_bytes(xs), to_le_bytes(ys), st


def decode_all(pinned: list[dict], dl: Path, jobs: int):
    work = [(str(dl / r["local_name"]), r) for r in pinned]
    if jobs <= 1:
        return [_decode_job(w) for w in work]
    import multiprocessing as mp
    ctx = mp.get_context("fork")
    with ctx.Pool(min(jobs, len(work))) as pool:
        return pool.map(_decode_job, work, chunksize=1)


def _check_font_stats(rec: dict, st: dict) -> None:
    if st["glyphs"] != EXPECTED_GLYPHS:
        raise SystemExit(f"{rec['local_name']}: {st['glyphs']} glyphs != {EXPECTED_GLYPHS}")
    if st["glyph_failures"]:
        raise SystemExit(f"{rec['local_name']}: {st['glyph_failures']} glyph failures; first: {st['first_error']}")
    ops = st["ops"]
    if ops.get("fixed_fraction", 0) != ops.get("fraction_in_hints", 0):
        raise SystemExit(f"{rec['local_name']}: fractional 16.16 operands outside stem hints")
    if not st["is_cid"]:
        raise SystemExit(f"{rec['local_name']}: not a CID-keyed CFF")


def _new_totals() -> dict:
    return {"samples": 0, "values": 0, "bytes": 0, "min": None, "max": None, "zeros": 0}


def _add_totals(tot: dict, vs: dict, nbytes: int) -> None:
    tot["samples"] += 1
    tot["values"] += vs["count"]
    tot["bytes"] += nbytes
    tot["zeros"] += vs["zeros"]
    tot["min"] = vs["min"] if tot["min"] is None else min(tot["min"], vs["min"])
    tot["max"] = vs["max"] if tot["max"] is None else max(tot["max"], vs["max"])


def _check_sample_values(name: str, vs: dict) -> None:
    if vs["count"] < 1000:
        raise SystemExit(f"{name}: only {vs['count']} values")
    if vs["min"] == vs["max"] or vs["distinct"] < 100:
        raise SystemExit(f"{name}: degenerate ({vs['distinct']} distinct values)")
    if vs["min"] < -VALUE_LIMIT or vs["max"] > VALUE_LIMIT:
        raise SystemExit(f"{name}: value outside +/-{VALUE_LIMIT}")
    if vs["mode_fraction"] >= 0.5:
        raise SystemExit(f"{name}: dominant value fraction {vs['mode_fraction']}")


def cmd_build(args: argparse.Namespace) -> None:
    pinned = load_pinned(Path(args.fonts_tsv))
    dl = Path(args.download_dir)
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for sid in SERIES_IDS:
        sdir = samples_dir / sid
        sdir.mkdir(parents=True, exist_ok=True)
        for old in sdir.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    results = decode_all(pinned, dl, args.jobs)
    rows = []
    per_font = []
    totals = {sid: _new_totals() for sid in SERIES_IDS}
    for rec, bx, by, st in results:
        _check_font_stats(rec, st)
        font_entry = {"font": rec["local_name"], "style": rec["style"], **st}
        for sid, raw in ((SERIES_DX, bx), (SERIES_DY, by)):
            vals = from_le_bytes(raw)
            vs = value_stats(vals)
            _check_sample_values(f"{sid}/{rec['local_name']}", vs)
            out = samples_dir / sid / sample_name(rec)
            out.write_bytes(raw)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(out.resolve().relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "min": vs["min"],
                "max": vs["max"],
                "sha256": hashlib.sha256(raw).hexdigest(),
                "source_file": rec["path"],
                "source_sha256": rec["sha256"],
                "font_style": rec["style"],
                "glyphs": st["glyphs"],
            })
            font_entry[sid] = vs
            _add_totals(totals[sid], vs, len(raw))
        per_font.append(font_entry)
        print(f"{rec['local_name']}: glyphs={st['glyphs']} failures={st['glyph_failures']} "
              f"dx={font_entry[SERIES_DX]['count']} dy={font_entry[SERIES_DY]['count']} ops={st['ops']}")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "fonts_pinned": len(pinned),
        "fonts_kept": len(per_font),
        "series": totals,
        "total_bytes": sum(t["bytes"] for t in totals.values()),
        "fonts": per_font,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    for sid in SERIES_IDS:
        print(sid, json.dumps(totals[sid], sort_keys=True))
    print(f"total_bytes={summary['total_bytes']}")


def cmd_verify(args: argparse.Namespace) -> None:
    pinned = load_pinned(Path(args.fonts_tsv))
    dl = Path(args.download_dir)
    data_root = Path(args.data_root).resolve()
    index_rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if len(index_rows) != 2 * len(pinned):
        raise SystemExit(f"index has {len(index_rows)} rows, expected {2 * len(pinned)}")
    by_key = {}
    for r in index_rows:
        for k, want in (("dataset_id", DATASET_ID), ("numeric_kind", "int"), ("bit_width", 16),
                        ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != want:
                raise SystemExit(f"index row {r.get('sample_path')}: {k}={r.get(k)!r}")
        if r["series_id"] not in SERIES_IDS:
            raise SystemExit(f"unexpected series {r['series_id']}")
        key = (r["series_id"], Path(r["sample_path"]).name)
        if key in by_key:
            raise SystemExit(f"duplicate index row {key}")
        by_key[key] = r
    # independent re-decode of every pinned font
    results = decode_all(pinned, dl, args.jobs)
    totals = {sid: _new_totals() for sid in SERIES_IDS}
    for rec, bx, by, st in results:
        _check_font_stats(rec, st)
        for sid, raw in ((SERIES_DX, bx), (SERIES_DY, by)):
            r = by_key.get((sid, sample_name(rec)))
            if r is None:
                raise SystemExit(f"missing index row for {sid}/{sample_name(rec)}")
            stored = (data_root / r["sample_path"]).read_bytes()
            if stored != raw:
                raise SystemExit(f"{r['sample_path']}: stored bytes differ from re-decode")
            vals = from_le_bytes(stored)          # stats from the STORED int16 values
            vs = value_stats(vals)
            _check_sample_values(r["sample_path"], vs)
            if (r["value_count"] != vs["count"] or r["sample_size_bytes"] != len(stored)
                    or r["min"] != vs["min"] or r["max"] != vs["max"]
                    or r["sha256"] != hashlib.sha256(stored).hexdigest()
                    or r["glyphs"] != EXPECTED_GLYPHS):
                raise SystemExit(f"{r['sample_path']}: index row disagrees with stored sample")
            _add_totals(totals[sid], vs, len(stored))
    # stray files
    for sid in SERIES_IDS:
        sdir = data_root / "samples" / DATASET_ID / sid
        names = {p.name for p in sdir.glob("*")}
        want = {sample_name(r) for r in pinned}
        if names != want:
            raise SystemExit(f"{sid}: sample dir contents differ from pinned fonts: {sorted(names ^ want)}")
    # stats file and manifest totals
    for sid in SERIES_IDS:
        if stats["series"][sid] != totals[sid]:
            raise SystemExit(f"{sid}: ingest_stats totals differ from recomputed {totals[sid]}")
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    for sid in SERIES_IDS:
        ms = mseries.get(sid)
        if ms is None:
            raise SystemExit(f"manifest lacks series {sid}")
        if ms["sample_count"] != totals[sid]["samples"] or ms["total_size_bytes"] != totals[sid]["bytes"]:
            raise SystemExit(f"manifest {sid}: sample_count/total_size_bytes {ms['sample_count']}/"
                             f"{ms['total_size_bytes']} != realized {totals[sid]['samples']}/{totals[sid]['bytes']}")
    for sid in SERIES_IDS:
        print(sid, json.dumps(totals[sid], sort_keys=True))
    print(f"verify ok: {len(pinned)} fonts x {len(SERIES_IDS)} series, {EXPECTED_GLYPHS} glyphs each, 0 failures")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-downloads")
    p.add_argument("--fonts-tsv", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--delete-invalid", action="store_true")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--fonts-tsv", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--jobs", type=int, default=min(14, os.cpu_count() or 1))
        if name == "build":
            p.add_argument("--samples-dir", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        cmd_check_downloads(args)
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
