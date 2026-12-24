"""Minimal pure-stdlib reader for IXPE Level-1 event files (gzip prefix), PIX_PHAS track images.

An IXPE L1 event file (ixpeNNNNNNNN_detN_evt1_vNN.fits.gz) is one gzip stream
holding: a primary HDU (header only), the EVENTS BINTABLE header, the
fixed-width EVENTS table (NAXIS1 bytes x NAXIS2 rows), then the
variable-length-array heap (PCOUNT bytes, starting THEAP bytes after the start
of the table data, default NAXIS1*NAXIS2), then trailing HDUs.

Column PIX_PHAS (TFORM 'QI(3952)') is a heap descriptor: per row a big-endian
int64 element count and int64 byte offset into the heap; the elements are
big-endian int16 ROI pixel amplitudes. This recipe keeps the PIX_PHAS arrays
of the first N_EVENTS rows, so it needs the decoded stream up to
table_offset + heap_start + max(offset + 2*count) over those rows. That end is
a bounded prefix of the gzip stream. zlib.decompressobj(31) decodes a
truncated stream without its trailer; members are chained if a file happens to
be multi-member.

Used by download_check.py, build.py and discover.py. verify.sh uses its own reader.
"""
from __future__ import annotations

from array import array
import re
import struct
import sys
import zlib

BLOCK = 2880
# Fixed number of leading whole events kept per file (same for every file).
N_EVENTS = 3000
# FITS binary-table type codes -> bytes per element ('X' handled separately).
TYPE_WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8,
              "C": 8, "M": 16, "P": 8, "Q": 16}
TFORM_RE = re.compile(r"^(\d*)([LXBIJKAEDCMPQ])(.*)$")
PIX_TFORM_RE = re.compile(r"^1?QI\((\d+)\)$")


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
    rest = m.group(3)
    if rest and code not in "PQ":
        raise FitsError(f"unsupported TFORM {tform!r}")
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


def check_native_regime(ev: dict, where: str = "") -> None:
    """Require the unscaled on-board ADC regime of PIX_PHAS (ZSUPTHR=18, no amplitude rescaling).

    HEASoft 6.36 / TLM2FITS 1.11 Level-1 files of observations from mid-2025 on carry
    XPPHASCL=T with PHASCALE=0.688: the stored amplitudes are rescaled (lowest nonzero
    value 17 or 12 instead of the 18-ADC suppression threshold, max ~4,000 instead of
    ~7,000), and ZSUPTHR moved from 18 to 26. Those files are a different value regime
    and are rejected. Reprocessed cycle-1 files carry XPPHASCL=T with PHASCALE=1.0
    (no rescaling; value distribution identical to the TLM2FITS 1.5-1.9 files) and are
    accepted. XPPEDMAP is recorded but not used as a filter (see README)."""
    scale = ev.get("PHASCALE", 1.0)
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or float(scale) != 1.0:
        raise FitsError(f"{where}PHASCALE={scale!r}: rescaled PIX_PHAS regime is excluded (want absent or 1.0)")
    if ev.get("ZSUPTHR") != 18:
        raise FitsError(f"{where}ZSUPTHR={ev.get('ZSUPTHR')!r}, want 18")


def pix_layout(ev: dict) -> dict:
    """Validate the EVENTS layout for PIX_PHAS extraction and return offsets.

    Keys: naxis1, naxis2, pcount, heap_start (bytes after table start: THEAP or
    NAXIS1*NAXIS2), pix_off, pix_maxlen, roi_off, numpix_off, minx_off,
    maxx_off, miny_off, maxy_off, status_off, status2_off.
    """
    cols, width = column_layout(ev)
    naxis1, naxis2 = int(ev["NAXIS1"]), int(ev["NAXIS2"])
    if width != naxis1:
        raise FitsError(f"TFORM widths sum to {width}, NAXIS1={naxis1}")
    if int(ev.get("BITPIX", 0)) != 8 or int(ev.get("NAXIS", 0)) != 2 or int(ev.get("GCOUNT", 1)) != 1:
        raise FitsError("EVENTS is not a standard 8-bit 2-axis table")
    need = {"PIX_PHAS": None, "ROI_SIZE": "1J", "NUM_PIX": "1I", "MIN_CHIPX": "1I", "MAX_CHIPX": "1I",
            "MIN_CHIPY": "1I", "MAX_CHIPY": "1I", "STATUS": "16X", "STATUS2": "16X"}
    for name, tform in need.items():
        if name not in cols:
            raise FitsError(f"column {name} missing")
        if tform is not None and cols[name][2] != tform:
            raise FitsError(f"{name} TFORM {cols[name][2]!r}, want {tform!r}")
    i, pix_off, pix_tform = cols["PIX_PHAS"]
    m = PIX_TFORM_RE.match(pix_tform)
    if not m:
        raise FitsError(f"PIX_PHAS TFORM {pix_tform!r}, want 'QI(n)' (int16 heap array, 64-bit descriptor)")
    for key in ("TZERO", "TSCAL", "TNULL"):
        if f"{key}{i}" in ev:
            # A scaled (e.g. TZERO=32768 -> uint16) or null-flagged PIX_PHAS
            # would change the meaning of the stored integers; reject.
            raise FitsError(f"PIX_PHAS carries {key}{i}={ev[f'{key}{i}']!r}; policy rejects scaled/null columns")
    pcount = int(ev.get("PCOUNT", 0))
    heap_start = int(ev.get("THEAP", naxis1 * naxis2))
    if heap_start < naxis1 * naxis2:
        raise FitsError(f"THEAP {heap_start} inside the table")
    if pcount <= 0:
        raise FitsError("PCOUNT is 0: no heap")
    return {"naxis1": naxis1, "naxis2": naxis2, "pcount": pcount, "heap_start": heap_start,
            "pix_off": pix_off, "pix_maxlen": int(m.group(1)), "roi_off": cols["ROI_SIZE"][1],
            "numpix_off": cols["NUM_PIX"][1], "minx_off": cols["MIN_CHIPX"][1], "maxx_off": cols["MAX_CHIPX"][1],
            "miny_off": cols["MIN_CHIPY"][1], "maxy_off": cols["MAX_CHIPY"][1],
            "status_off": cols["STATUS"][1], "status2_off": cols["STATUS2"][1]}


def table_end(table_off: int, lay: dict) -> int:
    return table_off + lay["naxis1"] * lay["naxis2"]


def read_rows(buf: bytes, table_off: int, lay: dict, n: int):
    """Return per-row tuples (count, offset, roi_size, num_pix, rect_area, status, status2) for the first n rows."""
    if lay["naxis2"] < n:
        raise FitsError(f"table has {lay['naxis2']} rows, need {n}")
    end = table_off + lay["naxis1"] * n
    if len(buf) < end:
        raise FitsError(f"decoded prefix has {len(buf)} bytes, row {n} ends at {end}")
    rows = []
    n1 = lay["naxis1"]
    for r in range(n):
        base = table_off + r * n1
        cnt, off = struct.unpack_from(">qq", buf, base + lay["pix_off"])
        roi = struct.unpack_from(">i", buf, base + lay["roi_off"])[0]
        nump = struct.unpack_from(">h", buf, base + lay["numpix_off"])[0]
        x0 = struct.unpack_from(">h", buf, base + lay["minx_off"])[0]
        x1 = struct.unpack_from(">h", buf, base + lay["maxx_off"])[0]
        y0 = struct.unpack_from(">h", buf, base + lay["miny_off"])[0]
        y1 = struct.unpack_from(">h", buf, base + lay["maxy_off"])[0]
        s1 = struct.unpack_from(">H", buf, base + lay["status_off"])[0]
        s2 = struct.unpack_from(">H", buf, base + lay["status2_off"])[0]
        rows.append((cnt, off, roi, nump, (x1 - x0 + 1) * (y1 - y0 + 1), s1, s2))
    return rows


def heap_need(table_off: int, lay: dict, rows) -> int:
    """Decoded stream length needed to hold the PIX_PHAS arrays of `rows`."""
    return table_off + lay["heap_start"] + max(off + 2 * cnt for cnt, off, *_ in rows)


def check_descriptors(lay: dict, rows) -> bool:
    """Structural checks on the descriptors; returns whether offsets are contiguous in row order."""
    contiguous = True
    prev_end = None
    for r, (cnt, off, roi, _nump, rect, _s1, _s2) in enumerate(rows):
        if cnt <= 0 or cnt > lay["pix_maxlen"]:
            raise FitsError(f"row {r + 1}: PIX_PHAS count {cnt} outside 1..{lay['pix_maxlen']}")
        if off < 0 or off + 2 * cnt > lay["pcount"]:
            raise FitsError(f"row {r + 1}: PIX_PHAS heap range {off}+{2 * cnt} outside PCOUNT {lay['pcount']}")
        if cnt != roi or cnt != rect:
            raise FitsError(f"row {r + 1}: PIX_PHAS count {cnt} != ROI_SIZE {roi} / ROI rectangle {rect}")
        if prev_end is not None and off != prev_end:
            contiguous = False
        prev_end = off + 2 * cnt
    return contiguous


def extract_pix(buf: bytes, table_off: int, lay: dict, rows) -> array:
    """Concatenate the PIX_PHAS arrays of `rows` in row order as array('h') in native byte order."""
    heap0 = table_off + lay["heap_start"]
    need = heap_need(table_off, lay, rows)
    if len(buf) < need:
        raise FitsError(f"decoded prefix has {len(buf)} bytes, PIX_PHAS of the kept events end at {need}")
    out = array("h")
    for cnt, off, *_ in rows:
        a = array("h")
        a.frombytes(buf[heap0 + off:heap0 + off + 2 * cnt])
        out.extend(a)
    if sys.byteorder == "little":
        out.byteswap()  # stored big-endian
    return out


def to_le_bytes(values: array) -> bytes:
    a = array(values.typecode, values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()
