"""FITS / tile-compressed RICE_1 (BYTEPIX=1) helpers for the hmi.B_720s disambig / confid_map recipe.

Pure standard library. Used by check_payload.py and build.py. verify.py does
NOT import this module: it has its own header walker, its own checksum
routine and a byte-wise Rice decoder, so the emitted samples are re-derived
independently. (Adapted from the accepted recipe jsoc_hmi_sharp_patch_masks_u8,
which decodes the same CFITSIO layout for hmi.sharp_720s cutouts.)

hmi.B_720s `disambig` and `confid_map` segments are CFITSIO tile-compressed
signed-byte images:
  * empty primary HDU (NAXIS 0, EXTEND T);
  * BINTABLE with one 1PB(n) column COMPRESSED_DATA, ZBITPIX 8, ZCMPTYPE RICE_1,
    BLOCKSIZE 32, BYTEPIX 1, one tile per image row (ZTILE1 = ZNAXIS1 = 4096,
    ZTILE2 = 1, so NAXIS2 = ZNAXIS2 = 4096 rows), BZERO -128, BSCALE 1, BLANK 0.

Rice decoding follows CFITSIO fits_rdecomp_byte (ricecomp.c):
  * a tile starts with the first stored byte verbatim (the seed);
  * then per block of 32 pixels (the last block of a row may be shorter) a
    3-bit code fs+1:
      fs < 0  -> every pixel of the block equals the previous pixel;
      fs == 6 -> each zigzag-mapped difference stored verbatim in 8 bits;
      else    -> unary quotient (zeros ended by a one bit) then fs low bits;
  * the mapped difference m is un-zigzagged (even -> m >> 1, odd -> ~(m >> 1))
    and accumulated onto the previous stored byte modulo 256;
  * the encoder flushes to a byte boundary, so a valid tile is consumed to
    within its final byte.

Stored bytes are unsigned 0..255; the physical value is stored + BZERO
(= stored - 128). Stored 0 is the BLANK (missing) value.
"""

from __future__ import annotations

import struct
import sys
from array import array

BLOCK = 2880
CARD = 80
FSBITS = 3
FSMAX = 6
BBITS = 8
BZERO = -128
BLANK_STORED = 0
NX = NY = 4096

# Physical codes documented in Hoeksema et al. 2014 (Sol. Phys. 289, 3483), Appendix A:
#   disambig   : 3-bit azimuth-flip word, 0..7 (off-disk pixels are 0);
#   confid_map : inversion confidence index 0 (best) .. 6 (missing input Stokes, i.e. off-disk).
SEGMENT_CODES = {
    "disambig": tuple(range(8)),
    "confid_map": tuple(range(7)),
}
# Value expected at the four image corners (always off the solar disk).
OFF_DISK_CODE = {"disambig": 0, "confid_map": 6}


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
    "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "GCOUNT": 1, "TFIELDS": 1,
    "TTYPE1": "COMPRESSED_DATA", "ZIMAGE": True, "ZBITPIX": 8, "ZNAXIS": 2, "ZTILE2": 1,
    "ZCMPTYPE": "RICE_1", "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 1,
    "BZERO": BZERO, "BSCALE": 1, "BLANK": BLANK_STORED,
}
REGIME_ABSENT = ("ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0", "THEAP", "TFORM2", "ZNAME3", "ZNAXIS3")


def regime_problems(table: dict) -> list[str]:
    bad = []
    for key, want in REGIME_EXACT.items():
        got = table.get(key)
        if isinstance(want, str):
            ok = isinstance(got, str) and got.strip() == want
        elif isinstance(want, bool):
            ok = got is want
        else:
            ok = got is not None and not isinstance(got, (bool, str)) and float(got) == float(want)
        if not ok:
            bad.append(f"{key}={got!r} (want {want!r})")
    for key in REGIME_ABSENT:
        if key in table:
            bad.append(f"unexpected keyword {key}")
    if table.get("ZTILE1") != table.get("ZNAXIS1"):
        bad.append("ZTILE1 != ZNAXIS1 (expected one tile per image row)")
    if table.get("NAXIS2") != table.get("ZNAXIS2"):
        bad.append("NAXIS2 (tile rows) != ZNAXIS2 (image rows)")
    for key in ("ZNAXIS1", "ZNAXIS2", "PCOUNT"):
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
def rice_decode_tile(buf: bytes, nx: int, nblock: int = 32) -> bytes:
    """Decode one RICE_1 BYTEPIX=1 tile into nx stored (unsigned) bytes."""
    if len(buf) < 1:
        raise FitsError("Rice tile shorter than its 1-byte seed")
    lastpix = buf[0]
    nbytes = len(buf) - 1
    nbits_total = nbytes * 8
    bits = bin(int.from_bytes(buf[1:], "big"))[2:].zfill(nbits_total) if nbytes else ""
    out = bytearray()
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
            out.extend(bytes((lastpix,)) * n)
        elif fs == FSMAX:
            end = p + BBITS * n
            if end > nbits_total:
                raise FitsError("Rice stream ended inside a verbatim block")
            for q in range(p, end, BBITS):
                m = int(bits[q:q + BBITS], 2)
                if m & 1:
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFF
                append(lastpix)
            p = end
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
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFF
                append(lastpix)
        i = imax
    if (p + 7) // 8 != nbytes:
        raise FitsError(f"Rice tile length mismatch: used {p} bits of {nbytes} bytes")
    return bytes(out)


def decode_segment(blob: bytes):
    """Return (stored_bytes, nx, ny, table_cards) for one segment file.

    stored_bytes are row-major (FITS axis 1 fastest, first FITS row first),
    one unsigned stored byte per pixel; physical = stored - 128.
    """
    primary, pos = read_header(blob, 0)
    if primary.get("SIMPLE") is not True or primary.get("NAXIS") != 0 or primary.get("EXTEND") is not True:
        raise FitsError("primary HDU is not an empty SIMPLE/EXTEND header")
    if pos != BLOCK:
        raise FitsError("primary header is not exactly one block")
    table, data_off = read_header(blob, pos)
    probs = regime_problems(table)
    if probs:
        raise FitsError("header regime: " + "; ".join(probs))
    nx, ny = int(table["ZNAXIS1"]), int(table["ZNAXIS2"])
    nbytes = 8 * ny + int(table["PCOUNT"])
    if data_off + padded(nbytes) != len(blob):
        raise FitsError(f"file length {len(blob)} != data end {data_off + padded(nbytes)}")
    if any(blob[data_off + nbytes:]):
        raise FitsError("non-zero bytes in data padding")
    datasum = ones_complement_sum(blob[data_off:])
    if str(datasum) != str(table["DATASUM"]).strip():
        raise FitsError(f"DATASUM mismatch: computed {datasum}, header {table['DATASUM']}")
    if ones_complement_sum(blob[pos:]) != 0xFFFFFFFF:
        raise FitsError("HDU CHECKSUM does not sum to -0")
    descs = struct.unpack(f">{2 * ny}i", blob[data_off:data_off + 8 * ny])
    heap = data_off + 8 * ny
    maxlen = int(str(table["TFORM1"]).strip()[4:-1])
    out = bytearray()
    for r in range(ny):
        n, off = descs[2 * r], descs[2 * r + 1]
        if n < 1 or n > maxlen or off < 0 or off + n > int(table["PCOUNT"]):
            raise FitsError(f"bad tile descriptor row {r}: len={n} off={off}")
        out += rice_decode_tile(blob[heap + off:heap + off + n], nx)
    if len(out) != nx * ny:
        raise FitsError("decoded pixel count mismatch")
    return bytes(out), nx, ny, table


def physical_histogram(stored: bytes) -> dict[int, int]:
    """Histogram of physical values (stored - 128); key -128 marks BLANK pixels."""
    return {v + BZERO: stored.count(v) for v in set(stored)}


def to_physical_u8(stored: bytes) -> bytes:
    """Map stored bytes to physical values (stored - 128) as uint8; caller must reject BLANK first."""
    table = bytes(((v + BZERO) & 0xFF) for v in range(256))
    return stored.translate(table)


def corner_values(values: bytes, nx: int, ny: int) -> set[int]:
    """Physical values at the four image corners (always off-disk for HMI full-disk images)."""
    return {values[0], values[nx - 1], values[(ny - 1) * nx], values[ny * nx - 1]}
