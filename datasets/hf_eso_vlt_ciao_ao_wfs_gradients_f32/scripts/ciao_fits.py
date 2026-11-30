#!/usr/bin/env python3
"""Minimal pure-stdlib FITS reader for ESO CIAO AOT telemetry records.

Only what the recipe needs: 2880-byte header blocks, 80-character cards,
HDU data-unit sizing (|BITPIX|/8 * GCOUNT * (PCOUNT + prod NAXISn), padded to
2880), BINTABLE row decoding for scalar/ASCII columns, and gzip-member
inflation with CRC32/ISIZE checks.
"""
from __future__ import annotations

import re
import struct
import zlib

BLOCK = 2880
CARD = 80

_TFORM = re.compile(r"^\s*(\d*)([LXBIJKAEDCMPQ])")
_TSIZE = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16, "P": 8, "Q": 16}


class FitsError(ValueError):
    pass


def parse_value(text: str):
    text = text.strip()
    if text.startswith("'"):
        out, i = [], 1
        while i < len(text):
            ch = text[i]
            if ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        return "".join(out).rstrip()
    value = text.split("/", 1)[0].strip()
    if value == "T":
        return True
    if value == "F":
        return False
    if value == "":
        return None
    try:
        if re.fullmatch(r"[+-]?\d+", value):
            return int(value)
        return float(value.replace("D", "E"))
    except ValueError:
        return value


def parse_header(buf: bytes, offset: int) -> tuple[dict, int]:
    """Parse one header starting at offset; return (cards, offset of data unit)."""
    cards: dict = {}
    pos = offset
    while True:
        if pos + BLOCK > len(buf):
            raise FitsError(f"truncated header at {offset}")
        block = buf[pos : pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, CARD):
            card = block[i : i + CARD].decode("ascii", "replace")
            key = card[:8].rstrip()
            if key == "END":
                return cards, pos
            if card[8:10] == "= " and key not in cards:
                cards[key] = parse_value(card[10:])


def data_size(cards: dict) -> int:
    bitpix = cards.get("BITPIX")
    naxis = cards.get("NAXIS")
    if not isinstance(bitpix, int) or bitpix not in (8, 16, 32, 64, -32, -64):
        raise FitsError(f"bad BITPIX {bitpix!r}")
    if not isinstance(naxis, int) or naxis < 0 or naxis > 999:
        raise FitsError(f"bad NAXIS {naxis!r}")
    if naxis == 0:
        return 0
    prod = 1
    for i in range(1, naxis + 1):
        n = cards.get(f"NAXIS{i}")
        if not isinstance(n, int) or n < 0:
            raise FitsError(f"bad NAXIS{i} {n!r}")
        prod *= n
    gcount = cards.get("GCOUNT", 1)
    pcount = cards.get("PCOUNT", 0)
    return abs(bitpix) // 8 * gcount * (pcount + prod)


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def _hdu_record(index: int, header_off: int, cards: dict, data_off: int) -> dict:
    naxis = cards.get("NAXIS", 0)
    return {
        "index": index,
        "header_offset": header_off,
        "cards": cards,
        "extname": cards.get("EXTNAME") if index else None,
        "xtension": cards.get("XTENSION"),
        "bitpix": cards.get("BITPIX"),
        "axes": [cards.get(f"NAXIS{i}") for i in range(1, naxis + 1)],
        "data_offset": data_off,
        "data_size": data_size(cards),
    }


def walk_hdus(buf: bytes) -> list[dict]:
    """Walk every HDU of a complete FITS file held in memory."""
    if buf[:30] != b"SIMPLE  =                    T":
        raise FitsError("missing SIMPLE = T primary header")
    if len(buf) % BLOCK:
        raise FitsError(f"FITS length {len(buf)} is not a multiple of 2880")
    hdus, pos = [], 0
    while pos < len(buf):
        cards, data_off = parse_header(buf, pos)
        rec = _hdu_record(len(hdus), pos, cards, data_off)
        if rec["index"] and not isinstance(rec["xtension"], str):
            raise FitsError(f"HDU {rec['index']} lacks XTENSION")
        end = data_off + padded(rec["data_size"])
        if end > len(buf):
            raise FitsError(f"HDU {rec['index']} data unit overruns file")
        hdus.append(rec)
        pos = end
    if pos != len(buf):
        raise FitsError("trailing bytes after last HDU")
    return hdus


def parse_header_block_stream(buf: bytes, stop_extname: str) -> list[dict]:
    """Walk HDU headers of a FITS prefix until the header of stop_extname."""
    hdus, pos = [], 0
    while pos < len(buf):
        cards, data_off = parse_header(buf, pos)
        rec = _hdu_record(len(hdus), pos, cards, data_off)
        hdus.append(rec)
        if rec["extname"] == stop_extname:
            break
        pos = data_off + padded(rec["data_size"])
    return hdus


def table_columns(cards: dict) -> list[tuple[str, int, str, int, int]]:
    """Return (name, repeat, code, byte_offset, byte_width) for each BINTABLE column."""
    cols, off = [], 0
    for i in range(1, int(cards.get("TFIELDS", 0)) + 1):
        form = str(cards.get(f"TFORM{i}", ""))
        m = _TFORM.match(form)
        if not m:
            raise FitsError(f"unsupported TFORM{i} {form!r}")
        rep = int(m.group(1) or 1)
        code = m.group(2)
        width = (rep + 7) // 8 if code == "X" else rep * _TSIZE[code]
        cols.append((str(cards.get(f"TTYPE{i}", f"COL{i}")), rep, code, off, width))
        off += width
    if off != cards.get("NAXIS1"):
        raise FitsError(f"BINTABLE row width {off} != NAXIS1 {cards.get('NAXIS1')}")
    return cols


def loops_rows(buf: bytes, hdu: dict) -> list[dict]:
    """Decode scalar A/D/E/J/K/I columns of a BINTABLE HDU."""
    cards = hdu["cards"]
    if cards.get("XTENSION") != "BINTABLE":
        raise FitsError("not a BINTABLE")
    cols = table_columns(cards)
    width, nrows = cards["NAXIS1"], cards["NAXIS2"]
    rows = []
    for r in range(nrows):
        base = hdu["data_offset"] + r * width
        row = {}
        for name, rep, code, off, w in cols:
            raw = buf[base + off : base + off + w]
            if code == "A":
                row[name] = raw.split(b"\0", 1)[0].decode("ascii", "replace").strip()
            elif rep == 1 and code in "DEJKI":
                row[name] = struct.unpack(">" + {"D": "d", "E": "f", "J": "i", "K": "q", "I": "h"}[code], raw)[0]
            else:
                row[name] = raw
        rows.append(row)
    return rows


def inflate_gzip_member(payload: bytes) -> bytes:
    """Inflate one complete single-member gzip file; check CRC32 and ISIZE."""
    if payload[:3] != b"\x1f\x8b\x08":
        raise FitsError("not a gzip/deflate member")
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = dec.decompress(payload) + dec.flush()
    if not dec.eof:
        raise FitsError("gzip stream truncated")
    if dec.unused_data:
        raise FitsError(f"{len(dec.unused_data)} trailing bytes after gzip member")
    crc, isize = struct.unpack("<II", payload[-8:])
    if zlib.crc32(out) & 0xFFFFFFFF != crc or len(out) & 0xFFFFFFFF != isize:
        raise FitsError("gzip CRC32/ISIZE mismatch")
    return out
