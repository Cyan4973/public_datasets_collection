#!/usr/bin/env python3
"""Independent channel-0 is[576] decoder used by verify.sh.

Shares only the Huffman code data (huffman_tables.py) with the build decoder
(mp3l3.py). Everything else is re-implemented differently: frames are walked
with struct, the bit reservoir is kept as a '0'/'1' text string, side
information is sliced from that text, and Huffman symbols are found by growing
a code-word prefix and looking it up in a {code string: symbol} dict (no
lookup tables). Channel 1 is skipped using its part2_3_length; channel 0 must
consume exactly part2_3_length bits.
"""
from __future__ import annotations

import struct
from array import array

from huffman_tables import BIG, QUAD_CODES, QUAD_LENGTHS, TABLE_SELECT


class DecodeError(ValueError):
    pass


BAND_EDGES_48K_LONG = (0, 4, 8, 12, 16, 20, 24, 30, 36, 42, 50, 60, 72, 88, 106, 128, 156, 190, 230, 276, 330, 384, 576)
SCF_BITS = {i: v for i, v in enumerate(((0, 0), (0, 1), (0, 2), (0, 3), (3, 0), (1, 1), (1, 2), (1, 3),
                                        (2, 1), (2, 2), (2, 3), (3, 1), (3, 2), (3, 3), (4, 2), (4, 3)))}
FRAME_BYTES = 960  # 144 * 320000 / 48000, padding never set


def _codebook(codes, lens, symbols):
    book = {}
    for c, l, s in zip(codes, lens, symbols):
        book[format(c, "0%db" % l)] = s
    return book, min(lens), max(lens)


PAIR_BOOKS = {t: _codebook(c, l, [divmod(k, d) for k in range(d * d)]) for t, (d, c, l) in BIG.items()}
QUAD_BOOKS = [_codebook(QUAD_CODES[s], QUAD_LENGTHS[s], [tuple((k >> (3 - j)) & 1 for j in range(4)) for k in range(16)])
              for s in (0, 1)]


def _id3_end(data: bytes) -> int:
    if data[:3] != b"ID3":
        raise DecodeError("no ID3v2 tag")
    sz = data[6:10]
    if any(b & 0x80 for b in sz):
        raise DecodeError("bad ID3v2 size")
    end = 10 + ((sz[0] << 21) | (sz[1] << 14) | (sz[2] << 7) | sz[3])
    tag = data[:end]
    i = tag.find(b"TSSE")
    if i < 0 or b"3.99.5" not in tag[i:i + 120]:
        raise DecodeError("TSSE tag missing or not LAME 3.99.5")
    while end < len(data) and data[end] == 0:
        end += 1
    return end


def _stream_end(data: bytes, start: int) -> int:
    end = len(data)
    if end - 128 >= start and data[end - 128:end - 125] == b"TAG":
        end -= 128
    return end


def _huff(bits: str, pos: int, book) -> tuple[object, int]:
    table, lo, hi = book
    for n in range(lo, hi + 1):
        sym = table.get(bits[pos:pos + n])
        if sym is not None:
            return sym, pos + n
    raise DecodeError(f"invalid Huffman code at bit {pos}")


def _decode_ch(bits: str, pos: int, end: int, gi: dict) -> list[int]:
    out = [0] * 576
    bv2 = gi["bv"] * 2
    if bv2 > 576:
        raise DecodeError("big_values > 288")
    if gi["ws"]:
        bounds = (36, 576)
    else:
        bounds = (BAND_EDGES_48K_LONG[min(gi["r0"] + 1, 22)], BAND_EDGES_48K_LONG[min(gi["r0"] + gi["r1"] + 2, 22)])
    i = 0
    while i < bv2:
        region = 0 if i < bounds[0] else (1 if i < bounds[1] else 2)
        sel = TABLE_SELECT[gi["ts"][region]]
        if sel is None:
            raise DecodeError(f"table_select {gi['ts'][region]} is not defined")
        base, lb = sel
        if base == 0:
            i += 2
            continue
        (x, y), pos = _huff(bits, pos, PAIR_BOOKS[base])
        pair = []
        for v in (x, y):
            if lb and v == 15:
                v += int(bits[pos:pos + lb], 2)
                pos += lb
            if v:
                if bits[pos] == "1":
                    v = -v
                pos += 1
            pair.append(v)
        out[i], out[i + 1] = pair
        i += 2
    if pos > end:
        raise DecodeError("big_values region exceeds part2_3_length")
    book = QUAD_BOOKS[gi["c1"]]
    while pos < end:
        if i > 572:
            raise DecodeError("bits left after the last spectral line")
        q, pos = _huff(bits, pos, book)
        vals = []
        for v in q:
            if v:
                v = -1 if bits[pos] == "1" else 1
                pos += 1
            vals.append(v)
        if pos > end:
            raise DecodeError("count1 quadruple straddles part2_3_length")
        out[i:i + 4] = vals
        i += 4
    return out


def _part2(gi: dict, gr: int, scfsi: str) -> int:
    a, b = SCF_BITS[gi["sc"]]
    if gi["bt"] == 2:
        return 17 * a + 18 * b if gi["mixed"] else 18 * a + 18 * b
    total = 0
    for band, cnt, w in ((0, 6, a), (1, 5, a), (2, 5, b), (3, 5, b)):
        if gr == 1 and scfsi[band] == "1":
            continue
        total += cnt * w
    return total


def decode_ch0(data: bytes) -> array:
    start = _id3_end(data)
    end = _stream_end(data, start)
    if (end - start) % FRAME_BYTES:
        raise DecodeError(f"stream length {end - start} is not a multiple of {FRAME_BYTES}")
    nframes = (end - start) // FRAME_BYTES
    first = data[start:start + FRAME_BYTES]
    if first[36:40] != b"Info":
        raise DecodeError("no LAME Info frame")
    flags = struct.unpack(">I", first[40:44])[0]
    if not flags & 1 or struct.unpack(">I", first[44:48])[0] != nframes - 1:
        raise DecodeError("Info frame count does not match the stream")
    lame_off = 44 + 4 * bool(flags & 1) + 4 * bool(flags & 2) + 100 * bool(flags & 4) + 4 * bool(flags & 8)
    if first[lame_off:lame_off + 9] != b"LAME3.99r":
        raise DecodeError("LAME tag is not LAME3.99r")
    res = ""          # reservoir as text bits, trimmed to the last few frames
    res_origin = 0    # absolute bit index of res[0]
    used_until = 0    # absolute bit index where the previous frame's granule data ended
    result = array("h")
    for k in range(1, nframes):
        off = start + k * FRAME_BYTES
        (hdr,) = struct.unpack(">I", data[off:off + 4])
        if hdr & 0xFFFFFEC0 != 0xFFFBE440:  # sync, MPEG-1, L3, no CRC, 320k, 48k, no pad, joint stereo
            raise DecodeError(f"unexpected header {hdr:08x} in frame {k}")
        if hdr & 0x10:
            raise DecodeError("intensity stereo")
        si = "".join(format(b, "08b") for b in data[off + 4:off + 36])
        md = data[off + 36:off + FRAME_BYTES]
        frame_md_bit = res_origin + len(res)
        res += "".join(format(b, "08b") for b in md)
        begin = frame_md_bit - int(si[0:9], 2) * 8
        if begin < used_until or begin < 0:
            raise DecodeError(f"main_data_begin inconsistent in frame {k}")
        scfsi = (si[12:16], si[16:20])
        p = 20
        gis = []
        for gr in range(2):
            for ch in range(2):
                f = {}
                f["len"] = int(si[p:p + 12], 2); p += 12
                f["bv"] = int(si[p:p + 9], 2); p += 9
                p += 8  # global_gain
                f["sc"] = int(si[p:p + 4], 2); p += 4
                f["ws"] = si[p] == "1"; p += 1
                if f["ws"]:
                    f["bt"] = int(si[p:p + 2], 2); p += 2
                    f["mixed"] = si[p] == "1"; p += 1
                    f["ts"] = (int(si[p:p + 5], 2), int(si[p + 5:p + 10], 2), 0); p += 10
                    p += 9
                    f["r0"] = f["r1"] = 0
                else:
                    f["bt"], f["mixed"] = 0, False
                    f["ts"] = (int(si[p:p + 5], 2), int(si[p + 5:p + 10], 2), int(si[p + 10:p + 15], 2)); p += 15
                    f["r0"] = int(si[p:p + 4], 2); p += 4
                    f["r1"] = int(si[p:p + 3], 2); p += 3
                p += 2  # preflag, scalefac_scale
                f["c1"] = int(si[p]); p += 1
                gis.append((gr, ch, f))
        cur = begin - res_origin
        for gr, ch, f in gis:
            stop = cur + f["len"]
            if stop > len(res):
                raise DecodeError(f"granule data beyond frame {k}")
            if ch == 0:
                p2 = _part2(f, gr, scfsi[0])
                if p2 > f["len"]:
                    raise DecodeError("part2 longer than part2_3_length")
                vals = _decode_ch(res, cur + p2, stop, f)
                result.extend(vals)
            cur = stop
        used_until = res_origin + cur
        if len(res) > 60000:
            cut = len(res) - 16000
            res = res[cut:]
            res_origin += cut
    return result
