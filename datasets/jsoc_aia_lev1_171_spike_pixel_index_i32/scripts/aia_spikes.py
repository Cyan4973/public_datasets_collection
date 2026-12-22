"""FITS / tile-compressed RICE_1 (BYTEPIX=4) helpers for the AIA level-1 spikes recipe.

Pure standard library. Used by check_payload.py and build.py. verify.py does
NOT import this module: it carries its own header walker, checksum routine and
an integer-accumulator Rice decoder so the emitted samples are re-derived
independently.

aia.lev1_euv_12s `spikes` segments are CFITSIO tile-compressed int32 images
of shape NSPIKES x 3 (FITS axis 1 = spike index, axis 2 = row):
  * empty primary HDU (BITPIX 16, NAXIS 0, EXTEND T);
  * BINTABLE with one 1PB(n) column COMPRESSED_DATA, ZBITPIX 32, ZNAXIS 2,
    ZNAXIS1 = NSPIKES, ZNAXIS2 = 3, ZTILE1 = ZNAXIS1, ZTILE2 = 1 (one tile per
    image row, NAXIS2 = 3), ZCMPTYPE RICE_1, BLOCKSIZE 32, BYTEPIX 4,
    BLANK -2147483648, no BZERO/BSCALE (physical = stored).
  * row 0 = linear pixel address of each spike on the 4096x4096 CCD lattice
    (y*4096+x), row 1 = original (spike) value, row 2 = value after
    replacement (MSSL SolarSoft wiki "AIARespike": data[*,0] location,
    data[*,1] original value, data[*,2] replaced value).

Rice decoding follows CFITSIO fits_rdecomp (ricecomp.c, 32-bit ints):
  * a tile starts with the first value verbatim as a 4-byte big-endian seed;
  * then per block of 32 pixels (the last block may be shorter) a 5-bit code
    fs+1:
      fs < 0   -> every pixel of the block equals the previous pixel;
      fs == 25 -> each zigzag-mapped difference stored verbatim in 32 bits;
      else     -> unary quotient (zeros ended by a one bit) then fs low bits;
  * the mapped difference m is un-zigzagged (even -> m >> 1, odd -> ~(m >> 1))
    and accumulated onto the previous value modulo 2**32 (two's complement);
  * the encoder flushes to a byte boundary, so a valid tile is consumed to
    within its final byte.
"""

from __future__ import annotations

import struct
import sys
from array import array

BLOCK = 2880
CARD = 80
FSBITS = 5
FSMAX = 25
BBITS = 32
BLANK = -2147483648
NPIX_CCD = 4096 * 4096
NROWS = 3


class FitsError(Exception):
    pass


# ---------------------------------------------------------------- headers
def parse_value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        out = []
        i = 1
        while i < len(raw):
            ch = raw[i]
            if ch == "'":
                if i + 1 < len(raw) and raw[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        return "".join(out).rstrip()
    value = raw.split("/", 1)[0].strip()
    if value == "T":
        return True
    if value == "F":
        return False
    if value == "":
        return None
    try:
        if any(c in value for c in ".EeDd") and not value.lstrip("+-").isdigit():
            return float(value.replace("D", "E").replace("d", "e"))
        return int(value)
    except ValueError:
        return value


def read_header(data: bytes, offset: int):
    """Return (cards, data_offset) of the FITS header starting at offset (first keyword wins)."""
    cards: dict = {}
    pos = offset
    while True:
        if pos + BLOCK > len(data):
            raise FitsError(f"truncated header at byte {pos}")
        block = data[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, CARD):
            try:
                text = block[i:i + CARD].decode("ascii")
            except UnicodeDecodeError as exc:
                raise FitsError("non-ASCII header card") from exc
            key = text[:8].rstrip()
            if key == "END":
                return cards, pos
            if text[8:10] == "= " and key not in ("COMMENT", "HISTORY", "") and key not in cards:
                cards[key] = parse_value(text[10:])


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


REGIME_EXACT = {
    "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": NROWS, "GCOUNT": 1,
    "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA", "ZIMAGE": True, "ZBITPIX": 32, "ZNAXIS": 2,
    "ZNAXIS2": NROWS, "ZTILE2": 1, "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32,
    "ZNAME2": "BYTEPIX", "ZVAL2": 4, "BLANK": BLANK,
}
REGIME_ABSENT = ("BZERO", "BSCALE", "ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0", "THEAP",
                 "TFORM2", "ZNAME3", "ZNAXIS3")


def regime_problems(table: dict) -> list[str]:
    bad = []
    for key, want in REGIME_EXACT.items():
        got = table.get(key)
        if isinstance(want, str):
            ok = isinstance(got, str) and got.strip() == want
        elif isinstance(want, bool):
            ok = got is want
        else:
            ok = isinstance(got, int) and not isinstance(got, bool) and got == want
        if not ok:
            bad.append(f"{key}={got!r} (want {want!r})")
    for key in REGIME_ABSENT:
        if key in table:
            bad.append(f"unexpected keyword {key}")
    if table.get("ZTILE1") != table.get("ZNAXIS1"):
        bad.append("ZTILE1 != ZNAXIS1 (expected one tile per image row)")
    for key in ("ZNAXIS1", "PCOUNT"):
        v = table.get(key)
        if not isinstance(v, int) or isinstance(v, bool) or v < (0 if key == "PCOUNT" else 1):
            bad.append(f"{key}={v!r}")
    tform = str(table.get("TFORM1", "")).strip()
    if not (tform.startswith("1PB(") and tform.endswith(")") and tform[4:-1].isdigit()):
        bad.append(f"TFORM1={tform!r} (want 1PB(n))")
    for key in ("DATASUM", "CHECKSUM"):
        if key not in table:
            bad.append(f"missing {key}")
    return bad


# ---------------------------------------------------------------- checksums
def ones_complement_sum(buf: bytes, start: int = 0) -> int:
    if len(buf) % 4:
        raise FitsError("checksum buffer is not word aligned")
    words = array("I")
    if words.itemsize != 4:
        raise FitsError("platform array('I') is not 32-bit")
    words.frombytes(buf)
    if sys.byteorder == "little":
        words.byteswap()
    total = start + sum(words)
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


# ---------------------------------------------------------------- Rice
def rice_decode_tile(buf: bytes, nx: int, nblock: int = 32) -> list[int]:
    """Decode one RICE_1 BYTEPIX=4 tile into nx signed 32-bit values."""
    if len(buf) < 4:
        raise FitsError("Rice tile shorter than its 4-byte seed")
    lastpix = int.from_bytes(buf[:4], "big")
    nbytes = len(buf) - 4
    nbits_total = nbytes * 8
    bits = bin(int.from_bytes(buf[4:], "big"))[2:].zfill(nbits_total) if nbytes else ""
    out: list[int] = []
    append = out.append
    find = bits.find
    p = 0
    i = 0
    while i < nx:
        if p + FSBITS > nbits_total:
            raise FitsError("Rice stream ended inside a block header")
        fs = int(bits[p:p + FSBITS], 2) - 1
        p += FSBITS
        imax = min(i + nblock, nx)
        n = imax - i
        if fs < 0:
            out.extend([lastpix] * n)
        elif fs == FSMAX:
            end = p + BBITS * n
            if end > nbits_total:
                raise FitsError("Rice stream ended inside a verbatim block")
            for q in range(p, end, BBITS):
                m = int(bits[q:q + BBITS], 2)
                if m & 1:
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFFFFFFFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFFFFFFFF
                append(lastpix)
            p = end
        elif fs > FSMAX:
            raise FitsError(f"Rice block code fs={fs} above FSMAX")
        else:
            for _ in range(n):
                one = find("1", p)
                if one < 0:
                    raise FitsError("Rice stream ended inside a unary code")
                zeros = one - p
                p = one + 1 + fs
                if p > nbits_total:
                    raise FitsError("Rice stream ended inside fs bits")
                m = (zeros << fs) | (int(bits[one + 1:p], 2) if fs else 0)
                if m & 1:
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFFFFFFFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFFFFFFFF
                append(lastpix)
        i = imax
    if (p + 7) // 8 != nbytes:
        raise FitsError(f"Rice tile length mismatch: used {p} bits of {nbytes} bytes")
    return [v - (1 << 32) if v & 0x80000000 else v for v in out]


def decode_spikes(blob: bytes):
    """Return (rows, nspikes, table_cards) for one aia.lev1 spikes.fits file.

    rows is a list of 3 lists of signed int32 values (row 0 = pixel address,
    row 1 = original value, row 2 = replacement value), each of length nspikes.
    """
    if not blob.startswith(b"SIMPLE  =                    T"):
        raise FitsError("not a FITS file")
    primary, pos = read_header(blob, 0)
    if primary.get("SIMPLE") is not True or primary.get("NAXIS") != 0 or primary.get("EXTEND") is not True:
        raise FitsError("primary HDU is not an empty SIMPLE/EXTEND header")
    if pos != BLOCK:
        raise FitsError("primary header is not exactly one block")
    table, data_off = read_header(blob, pos)
    probs = regime_problems(table)
    if probs:
        raise FitsError("header regime: " + "; ".join(probs))
    nx = int(table["ZNAXIS1"])
    nbytes = 8 * NROWS + int(table["PCOUNT"])
    if data_off + padded(nbytes) != len(blob):
        raise FitsError(f"file length {len(blob)} != data end {data_off + padded(nbytes)}")
    if any(blob[data_off + nbytes:]):
        raise FitsError("non-zero bytes in data padding")
    datasum = ones_complement_sum(blob[data_off:])
    if str(datasum) != str(table["DATASUM"]).strip():
        raise FitsError(f"DATASUM mismatch: computed {datasum}, header {table['DATASUM']}")
    if ones_complement_sum(blob[pos:]) != 0xFFFFFFFF:
        raise FitsError("HDU CHECKSUM does not sum to -0")
    descs = struct.unpack(f">{2 * NROWS}i", blob[data_off:data_off + 8 * NROWS])
    heap = data_off + 8 * NROWS
    maxlen = int(str(table["TFORM1"]).strip()[4:-1])
    rows = []
    for r in range(NROWS):
        n, off = descs[2 * r], descs[2 * r + 1]
        if n < 4 or n > maxlen or off < 0 or off + n > int(table["PCOUNT"]):
            raise FitsError(f"bad tile descriptor row {r}: len={n} off={off}")
        rows.append(rice_decode_tile(blob[heap + off:heap + off + n], nx))
    return rows, nx, table


MAX_RUNS = 3  # the level-1 despike makes 3 passes; each pass appends one ascending run


def ascending_runs(addr: list[int]) -> int:
    return 1 + sum(1 for i in range(1, len(addr)) if addr[i] < addr[i - 1])


def policy_reason(addr: list[int], nspikes: int) -> str:
    """Shared record policy on row 0 (pixel addresses); '' when the record is kept.

    Same rules as verify.py: length must equal the pinned NSPIKES keyword, no
    BLANK, every address inside the 4096x4096 CCD lattice, and at most 3
    ascending runs (the 3-pass despike structure seen in every probed record).
    """
    if len(addr) != nspikes:
        return "nspikes_mismatch"
    if BLANK in addr:
        return "blank_in_address_row"
    if min(addr) < 0 or max(addr) >= NPIX_CCD:
        return "address_out_of_range"
    if ascending_runs(addr) > MAX_RUNS:
        return "despike_run_structure"
    return ""


def int32_le(values: list[int]) -> bytes:
    arr = array("i", values)
    if arr.itemsize != 4:
        raise FitsError("platform array('i') is not 32-bit")
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()
