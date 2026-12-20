"""Minimal pure-stdlib reader for IXPE Level-1 event files (gzip prefix).

An IXPE L1 event file (ixpeNNNNNNNN_detN_evt1_vNN.fits.gz) is one gzip
stream holding: a primary HDU (header only), the EVENTS BINTABLE header, the
fixed-width EVENTS table (NAXIS1 bytes x NAXIS2 rows), and then the very large
variable-length heap (PIX_PHAS, PCOUNT bytes) and trailing HDUs. Everything
this recipe needs (headers + fixed table) sits in a bounded prefix of the
gzip stream, so only a prefix is downloaded. zlib.decompressobj(31) decodes a
truncated stream without its trailer; members are chained if the file
happens to be multi-member.

Used by download_check.py and build.py. verify.sh uses its own reader.
"""
from __future__ import annotations

from array import array
import re
import struct
import sys
import zlib

BLOCK = 2880
# FITS binary-table type codes -> bytes per element ('X' handled separately).
TYPE_WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8,
              "C": 8, "M": 16, "P": 8, "Q": 16}
TFORM_RE = re.compile(r"^(\d*)([LXBIJKAEDCMPQ])(.*)$")


class FitsError(ValueError):
    pass


def decompress_prefix(path_or_bytes, limit: int | None = None, chunk: int = 1 << 20) -> bytes:
    """Decode a (possibly truncated, possibly multi-member) gzip stream.

    Stops once at least `limit` uncompressed bytes are available (when given).
    A truncated final member is fine; corrupt deflate data raises zlib.error.
    """
    if isinstance(path_or_bytes, (bytes, bytearray, memoryview)):
        src = memoryview(path_or_bytes)
        reader = None
    else:
        reader = open(path_or_bytes, "rb")
        src = None
    out = bytearray()
    d = zlib.decompressobj(31)
    pos = 0
    try:
        while limit is None or len(out) < limit:
            if reader is not None:
                buf = reader.read(chunk)
            else:
                buf = bytes(src[pos:pos + chunk])
                pos += len(buf)
            if not buf:
                break
            while buf:
                out += d.decompress(buf)
                if d.eof:
                    buf = d.unused_data
                    d = zlib.decompressobj(31)
                    if buf and buf[:2] != b"\x1f\x8b":
                        break  # trailing garbage after the last member
                else:
                    buf = b""
    finally:
        if reader is not None:
            reader.close()
    return bytes(out)


def parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1:end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip()
    raw = raw.split("/", 1)[0].strip()
    if raw in ("T", "F"):
        return raw == "T"
    try:
        return int(raw)
    except ValueError:
        try:
            return float(raw.replace("D", "E"))
        except ValueError:
            return raw


def read_header(buf: bytes, pos: int):
    """Return (cards dict, data_offset). First occurrence of a key wins."""
    cards: dict = {}
    while True:
        block = buf[pos:pos + BLOCK]
        if len(block) < BLOCK:
            raise FitsError("truncated FITS header")
        pos += BLOCK
        for k in range(36):
            card = block[80 * k:80 * k + 80].decode("ascii", errors="strict")
            key = card[:8].strip()
            if key == "END" and not card[3:].strip():
                return cards, pos
            if card[8:10] == "= " and key not in cards:
                cards[key] = parse_value(card[10:])


def data_size(cards: dict) -> int:
    naxis = int(cards.get("NAXIS", 0))
    if naxis == 0:
        return 0
    n = abs(int(cards["BITPIX"])) // 8
    for a in range(1, naxis + 1):
        n *= int(cards[f"NAXIS{a}"])
    return int(cards.get("GCOUNT", 1)) * (n + int(cards.get("PCOUNT", 0)))


def tform_bytes(tform: str) -> int:
    m = TFORM_RE.match(tform.strip())
    if not m:
        raise FitsError(f"unsupported TFORM {tform!r}")
    rep = int(m.group(1)) if m.group(1) else 1
    code = m.group(2)
    if code == "X":
        return (rep + 7) // 8
    return rep * TYPE_WIDTH[code]


def column_layout(cards: dict):
    """Return {TTYPE: (index, byte_offset, tform)} and the summed row width."""
    cols = {}
    off = 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        tform = str(cards[f"TFORM{i}"]).strip()
        name = str(cards.get(f"TTYPE{i}", "")).strip()
        if name in cols:
            raise FitsError(f"duplicate column {name}")
        cols[name] = (i, off, tform)
        off += tform_bytes(tform)
    return cols, off


def locate_events(buf: bytes):
    """Parse primary + EVENTS headers from the start of the decoded stream.

    Returns (primary_cards, events_cards, table_offset). EVENTS must be the
    first extension (as in every IXPE L1 file).
    """
    if buf[:9] != b"SIMPLE  =":
        raise FitsError("not a FITS file (no SIMPLE card)")
    prim, pos = read_header(buf, 0)
    pos += -(-data_size(prim) // BLOCK) * BLOCK
    if buf[pos:pos + 8] != b"XTENSION":
        raise FitsError("no extension after primary HDU")
    ev, table_off = read_header(buf, pos)
    if ev.get("XTENSION") != "BINTABLE" or ev.get("EXTNAME") != "EVENTS":
        raise FitsError(f"first extension is {ev.get('XTENSION')}/{ev.get('EXTNAME')}, want BINTABLE/EVENTS")
    return prim, ev, table_off


def livetime_layout(ev: dict):
    """Validate the EVENTS layout and return (livetime_offset, time_offset, naxis1, naxis2)."""
    cols, width = column_layout(ev)
    naxis1, naxis2 = int(ev["NAXIS1"]), int(ev["NAXIS2"])
    if width != naxis1:
        raise FitsError(f"TFORM widths sum to {width}, NAXIS1={naxis1}")
    if int(ev.get("BITPIX", 0)) != 8 or int(ev.get("NAXIS", 0)) != 2 or int(ev.get("GCOUNT", 1)) != 1:
        raise FitsError("EVENTS is not a standard 8-bit 2-axis table")
    if "LIVETIME" not in cols or "TIME" not in cols:
        raise FitsError("LIVETIME or TIME column missing")
    i, lt_off, tform = cols["LIVETIME"]
    if tform != "1J":
        raise FitsError(f"LIVETIME TFORM {tform!r}, want '1J'")
    if str(ev.get(f"TUNIT{i}", "")).strip() != "us":
        raise FitsError(f"LIVETIME TUNIT {ev.get(f'TUNIT{i}')!r}, want 'us'")
    for key in ("TZERO", "TSCAL", "TNULL"):
        if f"{key}{i}" in ev:
            # A scaled or null-flagged LIVETIME would change the meaning of the
            # stored integers; reject rather than guess.
            raise FitsError(f"LIVETIME carries {key}{i}={ev[f'{key}{i}']!r}; policy rejects scaled/null columns")
    j, t_off, t_form = cols["TIME"]
    if t_form != "1D":
        raise FitsError(f"TIME TFORM {t_form!r}, want '1D'")
    return lt_off, t_off, naxis1, naxis2


def extract_livetime(buf: bytes, table_off: int, lt_off: int, naxis1: int, naxis2: int) -> array:
    """Return LIVETIME as array('i') in native byte order, in table row order."""
    end = table_off + naxis1 * naxis2
    if len(buf) < end:
        raise FitsError(f"decoded prefix has {len(buf)} bytes, table ends at {end}")
    rowfmt = struct.Struct(f">{lt_off}xi{naxis1 - lt_off - 4}x")
    out = array("i", (v for (v,) in rowfmt.iter_unpack(memoryview(buf)[table_off:end])))
    return out


def extract_time(buf: bytes, table_off: int, t_off: int, naxis1: int, naxis2: int) -> array:
    end = table_off + naxis1 * naxis2
    rowfmt = struct.Struct(f">{t_off}xd{naxis1 - t_off - 8}x")
    return array("d", (v for (v,) in rowfmt.iter_unpack(memoryview(buf)[table_off:end])))


def to_le_bytes(values: array) -> bytes:
    a = array(values.typecode, values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()
