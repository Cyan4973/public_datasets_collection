"""Shared FITS / tile-compressed RICE_1 helpers for the SDO/HMI Dopplergram recipe.

Pure standard library. Used by discover.py, check_payload.py and build.py.
verify.py deliberately does NOT import this module: it has its own header
walker, its own DATASUM routine and a second, byte-wise Rice decoder, so the
emitted samples are re-derived independently.

Rice decoding follows CFITSIO fits_rdecomp_short (ricecomp.c):
  * each compressed tile (here one image row of ZTILE1 = 4096 pixels) starts
    with the first pixel as a 2-byte big-endian integer (the seed);
  * then, per block of BLOCKSIZE (32) pixels, a 4-bit code fs+1:
      fs < 0   -> every pixel of the block equals the previous pixel;
      fs == 14 -> each zigzag-mapped difference is stored verbatim in 16 bits;
      else     -> unary quotient (zeros ended by a one bit) then fs low bits;
  * mapped difference m is un-zigzagged (even -> m >> 1, odd -> ~(m >> 1))
    and accumulated onto the previous pixel modulo 2**16 (int16 wraparound);
  * the encoder flushes to a byte boundary, so a valid tile is consumed to
    within its final byte.
"""

from __future__ import annotations

import hashlib
import struct
import sys
from array import array

BLOCK = 2880
CARD = 80
NX = NY = 4096
NPIX = NX * NY
BLANK = -32768
S3_PART_SIZE = 8 * 1024 * 1024  # part size behind the '-2' multipart ETags (checked on probe)

FSBITS = 4
FSMAX = 14
BBITS = 16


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
    """Parse one FITS header at offset.

    Returns (cards, duplicates, data_offset). The first occurrence of a keyword
    wins; later duplicates (HMI HelioCloud headers carry LICENSE twice) are
    returned in `duplicates` as (key, value) pairs.
    """
    cards: dict = {}
    dups: list = []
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
                return cards, dups, pos
            if text[8:10] == "= " and key not in ("COMMENT", "HISTORY", ""):
                val = parse_value(text[10:])
                if key in cards:
                    dups.append((key, val))
                else:
                    cards[key] = val


def hdu_layout(data: bytes):
    """Return (primary, table, table_dups, table_hdr_off, data_off, data_bytes)."""
    primary, _, pos = read_header(data, 0)
    if primary.get("SIMPLE") is not True or primary.get("NAXIS") != 0 or primary.get("EXTEND") is not True:
        raise FitsError("primary HDU is not an empty SIMPLE/EXTEND header")
    table, dups, data_off = read_header(data, pos)
    if table.get("XTENSION") != "BINTABLE":
        raise FitsError("first extension is not a BINTABLE")
    nbytes = int(table["NAXIS1"]) * int(table["NAXIS2"]) + int(table["PCOUNT"])
    return primary, table, dups, pos, data_off, nbytes


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


# ---------------------------------------------------------------- regime
REGIME_EXACT = {
    "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": NY,
    "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
    "ZIMAGE": True, "ZBITPIX": 16, "ZNAXIS": 2, "ZNAXIS1": NX, "ZNAXIS2": NY,
    "ZTILE1": NX, "ZTILE2": 1, "ZCMPTYPE": "RICE_1",
    "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 2,
    "TELESCOP": "SDO/HMI", "WAVELNTH": 6173.0, "BUNIT": "m/s", "CONTENT": "DOPPLERGRAM",
    "PROC_LEV": "level_2HC", "LICENSE": "CC0-1.0",
    "CDELT1": 0.5, "CDELT2": 0.5, "CRPIX1": 2048.5, "CRPIX2": 2048.5, "CROTA2": 0.0,
    "CTYPE1": "HPLN-TAN", "CTYPE2": "HPLT-TAN", "CADENCE": 720.0,
    "BLANK": BLANK, "BZERO": 0.0, "BSCALE": 0.5,
}
# Keywords that would change pixel semantics if present.
REGIME_ABSENT = ("ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0", "THEAP", "TFORM2", "ZNAME3")
REQUIRED = ("T_REC", "T_OBS", "QUALITY", "MISSVALS", "DATAVALS", "TOTVALS", "DATAMEDN",
            "DATAMIN", "DATAMAX", "RSUN_OBS", "OBS_VR", "DATASUM", "CHECKSUM", "INSTRUME", "FILENAME")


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
    for key in REQUIRED:
        if key not in table:
            bad.append(f"missing keyword {key}")
    tform = str(table.get("TFORM1", ""))
    if not (tform.startswith("1PB(") and tform.endswith(")")):
        bad.append(f"TFORM1={tform!r} (want 1PB(n))")
    if str(table.get("INSTRUME", "")).strip() not in ("HMI_SIDE1", "HMI_FRONT2", "HMI_COMBINED"):
        bad.append(f"INSTRUME={table.get('INSTRUME')!r}")
    return bad


# ---------------------------------------------------------------- checksums / ETag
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


def s3_etag(data: bytes, multipart: bool, part_size: int = S3_PART_SIZE) -> str:
    """S3 ETag: plain MD5 for single-part uploads, md5(concatenated part MD5s)-N otherwise.

    The 2010-2013 objects were uploaded in 8 MiB parts ('-2' ETags); the objects
    re-uploaded on 2025-11-12 (2014 onwards) are single-part (ETag = MD5).
    """
    if not multipart:
        return hashlib.md5(data).hexdigest()
    digests = [hashlib.md5(data[i:i + part_size]).digest() for i in range(0, len(data), part_size)]
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def etag_matches(data: bytes, pinned: str) -> bool:
    return s3_etag(data, "-" in pinned) == pinned


# ---------------------------------------------------------------- Rice
def rice_decode_tile(buf: bytes, nx: int, nblock: int = 32) -> array:
    """Decode one RICE_1 tile of BYTEPIX=2 into array('H') of nx raw uint16 words."""
    if len(buf) < 2:
        raise FitsError("Rice tile shorter than its 2-byte seed")
    lastpix = (buf[0] << 8) | buf[1]
    nbytes = len(buf) - 2
    nbits_total = nbytes * 8
    bits = bin(int.from_bytes(buf[2:], "big"))[2:].zfill(nbits_total) if nbytes else ""
    out = array("H")
    append = out.append
    find = bits.find
    p = 0
    i = 0
    while i < nx:
        if p + FSBITS > nbits_total:
            raise FitsError("Rice stream ended inside a block header")
        fs = int(bits[p:p + FSBITS], 2) - 1
        p += FSBITS
        imax = i + nblock
        if imax > nx:
            imax = nx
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
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFFFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFFFF
                append(lastpix)
            p = end
        elif fs == 0:
            for _ in range(n):
                one = find("1", p)
                if one < 0:
                    raise FitsError("Rice stream ended inside a unary code")
                m = one - p
                p = one + 1
                if m & 1:
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFFFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFFFF
                append(lastpix)
        else:
            for _ in range(n):
                one = find("1", p)
                if one < 0:
                    raise FitsError("Rice stream ended inside a unary code")
                zeros = one - p
                p = one + 1 + fs
                if p > nbits_total:
                    raise FitsError("Rice stream ended inside fs bits")
                m = (zeros << fs) | int(bits[one + 1:p], 2)
                if m & 1:
                    lastpix = (lastpix - (m >> 1) - 1) & 0xFFFF
                else:
                    lastpix = (lastpix + (m >> 1)) & 0xFFFF
                append(lastpix)
        i = imax
    if (p + 7) // 8 != nbytes:
        raise FitsError(f"Rice tile length mismatch: used {p} bits of {nbytes} bytes")
    return out


def tile_descriptors(blob: bytes, data_off: int, table: dict) -> list[tuple[int, int]]:
    nrows = int(table["NAXIS2"])
    raw = blob[data_off:data_off + 8 * nrows]
    vals = struct.unpack(f">{2 * nrows}i", raw)
    heap_off = data_off + 8 * nrows
    heap_len = int(table["PCOUNT"])
    maxlen = int(str(table["TFORM1"])[4:-1])
    out = []
    for r in range(nrows):
        n, off = vals[2 * r], vals[2 * r + 1]
        if n < 2 or n > maxlen or off < 0 or off + n > heap_len:
            raise FitsError(f"bad tile descriptor row {r}: len={n} off={off}")
        out.append((heap_off + off, n))
    return out


def decode_frame(blob: bytes):
    """Return (little-endian int16 frame bytes, table cards, duplicates)."""
    _, table, dups, _, data_off, nbytes = hdu_layout(blob)
    probs = regime_problems(table)
    if probs:
        raise FitsError("header regime: " + "; ".join(probs))
    if data_off + padded(nbytes) != len(blob):
        raise FitsError(f"file length {len(blob)} != data end {data_off + padded(nbytes)}")
    if any(blob[data_off + nbytes:]):
        raise FitsError("non-zero bytes in data padding")
    datasum = ones_complement_sum(blob[data_off:data_off + padded(nbytes)])
    if str(datasum) != str(table["DATASUM"]).strip():
        raise FitsError(f"DATASUM mismatch: computed {datasum}, header {table['DATASUM']}")
    frame = array("H")
    for off, n in tile_descriptors(blob, data_off, table):
        frame.extend(rice_decode_tile(blob[off:off + n], NX))
    if len(frame) != NPIX:
        raise FitsError("decoded pixel count mismatch")
    if sys.byteorder != "little":
        frame.byteswap()
    return frame.tobytes(), table, dups
