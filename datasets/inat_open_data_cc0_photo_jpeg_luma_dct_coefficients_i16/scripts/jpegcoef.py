#!/usr/bin/env python3
"""Pure-stdlib baseline (SOF0) JPEG header parser and quantized-coefficient decoders.

Two independent entropy decoders are provided:

* ``decode_luma_lut``: fast decoder used by build.  Splits the entropy-coded
  segment at RSTn markers, unstuffs 0xFF00, and decodes Huffman symbols with
  16-bit lookahead tables over a byte-refilled bit accumulator.
* ``decode_luma_ref``: reference decoder used by verify.  Reads raw scan bytes
  one bit at a time (T.81 F.2.2.5 NEXTBIT, unstuffing inline, detecting RSTn
  inline) and decodes with the MINCODE/MAXCODE/VALPTR procedure of T.81
  F.2.2.3.  It shares no decoding code with the fast decoder.

Both return an ``array('h')`` holding, for every MCU in scan order, the
quantized coefficients of each Y (first frame component) block of that MCU in
native MCU order (for 2x2 luma sampling: upper-left, upper-right, lower-left,
lower-right), 64 values per block in the zigzag order the file stores them,
with DC re-accumulated from DPCM differences to absolute values.  Chroma blocks
are fully decoded (to stay in sync) and discarded.
"""
from __future__ import annotations

import re
import struct
from array import array


class JpegError(ValueError):
    pass


def parse_headers(data: bytes) -> dict:
    """Parse markers up to and including the (single) SOS of a baseline JPEG."""
    if data[:2] != b"\xff\xd8":
        raise JpegError("missing SOI")
    i = 2
    info = {"dqt": {}, "dht": {}, "dri": 0, "sof": None, "app": [], "sos": None}
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            raise JpegError(f"expected marker at {i}")
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            raise JpegError("truncated marker")
        marker = data[i]
        i += 1
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            raise JpegError(f"unexpected standalone marker 0x{marker:02x}")
        if marker == 0xD9:
            raise JpegError("EOI before SOS")
        if i + 2 > n:
            raise JpegError("truncated segment length")
        length = struct.unpack(">H", data[i:i + 2])[0]
        if length < 2 or i + length > n:
            raise JpegError("truncated segment")
        seg = data[i + 2:i + length]
        if 0xE0 <= marker <= 0xEF:
            info["app"].append((marker, len(seg)))
        elif marker == 0xDB:
            j = 0
            while j < len(seg):
                pq, tq = seg[j] >> 4, seg[j] & 15
                size = 128 if pq else 64
                if j + 1 + size > len(seg):
                    raise JpegError("truncated DQT")
                info["dqt"][tq] = (pq, bytes(seg[j + 1:j + 1 + size]))
                j += 1 + size
        elif marker == 0xC4:
            j = 0
            while j < len(seg):
                tc, th = seg[j] >> 4, seg[j] & 15
                counts = list(seg[j + 1:j + 17])
                if len(counts) != 16:
                    raise JpegError("truncated DHT")
                total = sum(counts)
                vals = bytes(seg[j + 17:j + 17 + total])
                if len(vals) != total:
                    raise JpegError("truncated DHT values")
                info["dht"][(tc, th)] = (counts, vals)
                j += 17 + total
        elif 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if info["sof"] is not None:
                raise JpegError("multiple SOF")
            precision = seg[0]
            height, width = struct.unpack(">HH", seg[1:5])
            ncomp = seg[5]
            comps = []
            for k in range(ncomp):
                cid, hv, tq = seg[6 + 3 * k], seg[7 + 3 * k], seg[8 + 3 * k]
                comps.append({"id": cid, "h": hv >> 4, "v": hv & 15, "tq": tq})
            info["sof"] = {"marker": marker, "precision": precision, "width": width,
                           "height": height, "components": comps}
        elif marker == 0xDD:
            info["dri"] = struct.unpack(">H", seg[:2])[0]
        elif marker == 0xDA:
            ns = seg[0]
            sc = []
            for k in range(ns):
                sc.append({"id": seg[1 + 2 * k], "td": seg[2 + 2 * k] >> 4, "ta": seg[2 + 2 * k] & 15})
            ss, se, a = seg[1 + 2 * ns], seg[2 + 2 * ns], seg[3 + 2 * ns]
            info["sos"] = {"components": sc, "ss": ss, "se": se, "ah": a >> 4, "al": a & 15}
            info["scan_start"] = i + length
            return info
        i += length
    raise JpegError("no SOS found")


def check_baseline(info: dict) -> None:
    sof = info["sof"]
    if sof is None or sof["marker"] != 0xC0:
        raise JpegError("not baseline SOF0")
    if sof["precision"] != 8:
        raise JpegError("precision != 8")
    sos = info["sos"]
    if [c["id"] for c in sos["components"]] != [c["id"] for c in sof["components"]]:
        raise JpegError("scan is not a single interleaved scan of all components")
    if (sos["ss"], sos["se"], sos["ah"], sos["al"]) != (0, 63, 0, 0):
        raise JpegError("not a sequential full-spectrum scan")
    for c in sos["components"]:
        if (0, c["td"]) not in info["dht"] or (1, c["ta"]) not in info["dht"]:
            raise JpegError("missing Huffman table")


def geometry(info: dict) -> tuple[int, int, list[int]]:
    """Return (mcus_x, mcus_y, blocks_per_mcu_per_component)."""
    sof = info["sof"]
    comps = sof["components"]
    hmax = max(c["h"] for c in comps)
    vmax = max(c["v"] for c in comps)
    mx = -(-sof["width"] // (8 * hmax))
    my = -(-sof["height"] // (8 * vmax))
    return mx, my, [c["h"] * c["v"] for c in comps]


def _scan_tables(info: dict):
    sof_ids = [c["id"] for c in info["sof"]["components"]]
    out = []
    for c, sc in zip(info["sof"]["components"], info["sos"]["components"]):
        if sc["id"] != c["id"]:
            raise JpegError("scan component order differs from frame order")
        out.append((c, info["dht"][(0, sc["td"])], info["dht"][(1, sc["ta"])]))
    return sof_ids, out


# ---------------------------------------------------------------- fast decoder

def _build_lut(counts, vals):
    sym = bytearray(65536)
    ln = bytearray(65536)
    code = 0
    k = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            shift = 16 - length
            start = code << shift
            span = 1 << shift
            if start + span > 65536:
                raise JpegError("invalid Huffman table")
            sym[start:start + span] = bytes((vals[k],)) * span
            ln[start:start + span] = bytes((length,)) * span
            code += 1
            k += 1
        code <<= 1
    return bytes(sym), bytes(ln)


_MARKER_RE = re.compile(rb"\xff+([^\x00\xff])")


def split_scan(data: bytes, scan_start: int):
    """Split entropy-coded data into restart intervals; return (segments, eoi_end)."""
    segments = []
    pos = scan_start
    expect_rst = 0
    for m in _MARKER_RE.finditer(data, scan_start):
        code = m.group(1)[0]
        raw = data[pos:m.start()]
        segments.append(raw.replace(b"\xff\x00", b"\xff"))
        if 0xD0 <= code <= 0xD7:
            if code != 0xD0 + expect_rst:
                raise JpegError("RST marker out of sequence")
            expect_rst = (expect_rst + 1) & 7
            pos = m.end()
            continue
        if code == 0xD9:
            return segments, m.end()
        raise JpegError(f"unexpected marker 0x{code:02x} inside scan")
    raise JpegError("no EOI after scan")


def decode_luma_lut(data: bytes, info: dict | None = None) -> array:
    if info is None:
        info = parse_headers(data)
    check_baseline(info)
    mx, my, bpm = geometry(info)
    _, tabs = _scan_tables(info)
    comps = []
    for c, dc, ac in tabs:
        ds, dl = _build_lut(*dc)
        as_, al = _build_lut(*ac)
        comps.append((c["h"] * c["v"], ds, dl, as_, al))
    total_mcus = mx * my
    ny = bpm[0]
    out = array("h", bytes(2 * total_mcus * ny * 64))
    segments, eoi_end = split_scan(data, info["scan_start"])
    dri = info["dri"]
    if dri:
        expected_segments = -(-total_mcus // dri)
    else:
        expected_segments = 1
    if len(segments) != expected_segments:
        raise JpegError(f"restart segment count {len(segments)} != {expected_segments}")
    ncomp = len(comps)
    mcu = 0
    ob = 0  # output base (in values) of next Y block
    for seg_index, seg in enumerate(segments):
        seg_mcus = min(dri, total_mcus - mcu) if dri else total_mcus
        buf = seg + b"\x00" * 8
        seglen = len(seg)
        pos = 0
        acc = 0
        nbits = 0
        preds = [0] * ncomp
        for _ in range(seg_mcus):
            for ci in range(ncomp):
                nb, ds, dl, as_, al = comps[ci]
                pred = preds[ci]
                store = ci == 0
                for _b in range(nb):
                    # DC
                    if nbits < 27:
                        acc = ((acc & ((1 << nbits) - 1)) << 32) | int.from_bytes(buf[pos:pos + 4], "big")
                        pos += 4
                        nbits += 32
                    peek = (acc >> (nbits - 16)) & 0xFFFF
                    length = dl[peek]
                    if not length:
                        raise JpegError("invalid DC Huffman code")
                    s = ds[peek]
                    nbits -= length
                    if s:
                        if s > 11:
                            raise JpegError("DC magnitude category > 11")
                        nbits -= s
                        v = (acc >> nbits) & ((1 << s) - 1)
                        if v < (1 << (s - 1)):
                            v -= (1 << s) - 1
                        pred += v
                    if store:
                        out[ob] = pred
                    k = 1
                    while k < 64:
                        if nbits < 27:
                            acc = ((acc & ((1 << nbits) - 1)) << 32) | int.from_bytes(buf[pos:pos + 4], "big")
                            pos += 4
                            nbits += 32
                        peek = (acc >> (nbits - 16)) & 0xFFFF
                        length = al[peek]
                        if not length:
                            raise JpegError("invalid AC Huffman code")
                        rs = as_[peek]
                        nbits -= length
                        s = rs & 15
                        if s:
                            if s > 10:
                                raise JpegError("AC magnitude category > 10")
                            k += rs >> 4
                            if k > 63:
                                raise JpegError("AC run past end of block")
                            nbits -= s
                            v = (acc >> nbits) & ((1 << s) - 1)
                            if v < (1 << (s - 1)):
                                v -= (1 << s) - 1
                            if store:
                                out[ob + k] = v
                            k += 1
                        elif rs == 0xF0:
                            k += 16
                            if k > 64:
                                raise JpegError("ZRL past end of block")
                        elif rs == 0:
                            break
                        else:
                            raise JpegError("invalid AC symbol")
                    if store:
                        ob += 64
                preds[ci] = pred
            mcu += 1
        consumed_bits = pos * 8 - nbits
        if consumed_bits > seglen * 8:
            raise JpegError(f"segment {seg_index} over-read")
        pad = seglen * 8 - consumed_bits
        if pad > 7:
            raise JpegError(f"segment {seg_index} has {pad} unused bits")
        if pad:
            tail = seg[-1] & ((1 << pad) - 1)
            if tail != (1 << pad) - 1:
                raise JpegError(f"segment {seg_index} padding bits are not all ones")
    if mcu != total_mcus or ob != len(out):
        raise JpegError("MCU count mismatch")
    if eoi_end != len(data):
        trailing = data[eoi_end:]
        if trailing.strip(b"\x00"):
            raise JpegError(f"{len(trailing)} trailing bytes after EOI")
    return out


# ------------------------------------------------------- reference decoder

class _BitReader:
    """T.81 F.2.2.5 NEXTBIT over raw scan bytes with inline unstuffing."""

    def __init__(self, data: bytes, pos: int):
        self.data = data
        self.pos = pos
        self.cnt = 0
        self.b = 0
        self.marker = None

    def nextbit(self) -> int:
        if self.cnt == 0:
            if self.marker is not None:
                raise JpegError("read past marker")
            b = self.data[self.pos]
            self.pos += 1
            if b == 0xFF:
                b2 = self.data[self.pos]
                if b2 == 0:
                    self.pos += 1
                else:
                    raise JpegError(f"marker 0x{b2:02x} hit while decoding")
            self.b = b
            self.cnt = 8
        self.cnt -= 1
        return (self.b >> self.cnt) & 1

    def receive(self, s: int) -> int:
        v = 0
        for _ in range(s):
            v = (v << 1) | self.nextbit()
        return v

    def finish_interval(self) -> int:
        """Discard pad bits (must be ones); return the marker code that follows."""
        if self.cnt:
            pad = self.b & ((1 << self.cnt) - 1)
            if pad != (1 << self.cnt) - 1:
                raise JpegError("padding bits are not all ones")
            self.cnt = 0
        if self.data[self.pos] != 0xFF:
            raise JpegError("expected marker at end of interval")
        while self.data[self.pos] == 0xFF:
            self.pos += 1
        code = self.data[self.pos]
        self.pos += 1
        return code


class _HuffRef:
    def __init__(self, counts, vals):
        self.vals = vals
        self.mincode = [0] * 17
        self.maxcode = [-1] * 18
        self.valptr = [0] * 17
        code = 0
        k = 0
        for length in range(1, 17):
            n = counts[length - 1]
            if n:
                self.valptr[length] = k
                self.mincode[length] = code
                code += n
                k += n
                self.maxcode[length] = code - 1
            code <<= 1

    def decode(self, br: _BitReader) -> int:
        length = 1
        code = br.nextbit()
        while code > self.maxcode[length]:
            length += 1
            if length > 16:
                raise JpegError("bad Huffman code")
            code = (code << 1) | br.nextbit()
        return self.vals[self.valptr[length] + code - self.mincode[length]]


def _extend(v: int, t: int) -> int:
    return v - (1 << t) + 1 if v < (1 << (t - 1)) else v


def decode_luma_ref(data: bytes, info: dict | None = None) -> array:
    if info is None:
        info = parse_headers(data)
    check_baseline(info)
    mx, my, bpm = geometry(info)
    _, tabs = _scan_tables(info)
    comps = [(c["h"] * c["v"], _HuffRef(*dc), _HuffRef(*ac)) for c, dc, ac in tabs]
    total = mx * my
    ny = bpm[0]
    out = array("h", bytes(2 * total * ny * 64))
    br = _BitReader(data, info["scan_start"])
    dri = info["dri"]
    preds = [0] * len(comps)
    ob = 0
    rst = 0
    for mcu in range(total):
        if dri and mcu and mcu % dri == 0:
            code = br.finish_interval()
            if code != 0xD0 + rst:
                raise JpegError("expected RST marker")
            rst = (rst + 1) & 7
            preds = [0] * len(comps)
        for ci, (nb, hdc, hac) in enumerate(comps):
            for _ in range(nb):
                t = hdc.decode(br)
                diff = _extend(br.receive(t), t) if t else 0
                preds[ci] += diff
                block = [0] * 64
                block[0] = preds[ci]
                k = 1
                while k < 64:
                    rs = hac.decode(br)
                    r, s = rs >> 4, rs & 15
                    if s == 0:
                        if r == 15:
                            k += 16
                            continue
                        break
                    k += r
                    if k > 63:
                        raise JpegError("AC index overflow")
                    block[k] = _extend(br.receive(s), s)
                    k += 1
                if ci == 0:
                    out[ob:ob + 64] = array("h", block)
                    ob += 64
    if br.finish_interval() != 0xD9:
        raise JpegError("expected EOI")
    return out
