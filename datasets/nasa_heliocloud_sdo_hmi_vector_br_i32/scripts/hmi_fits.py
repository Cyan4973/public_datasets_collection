"""Shared FITS / tile-compressed RICE_1 (32-bit) helpers for the SDO/HMI Br recipe.

Pure standard library. Used by discover.py, check_payload.py and build.py.
verify.py deliberately does NOT import this module: it has its own header
walker, its own DATASUM routine and a second, byte-wise Rice decoder, so the
emitted samples are re-derived independently.

Rice decoding follows CFITSIO fits_rdecomp (ricecomp.c, the 4-byte-pixel
variant used for ZBITPIX 32 / BYTEPIX 4):
  * each compressed tile (here one image row of ZTILE1 = 4096 pixels) starts
    with the first pixel as a 4-byte big-endian integer (the seed);
  * then, per block of BLOCKSIZE (32) pixels, a 5-bit code fs+1:
      fs < 0   -> every pixel of the block equals the previous pixel;
      fs == 25 -> each zigzag-mapped difference is stored verbatim in 32 bits;
      else     -> unary quotient (zeros ended by a one bit) then fs low bits;
  * mapped difference m is un-zigzagged (even -> m >> 1, odd -> ~(m >> 1))
    and accumulated onto the previous pixel modulo 2**32 (int32 wraparound);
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
BLANK = -2147483648
S3_PART_SIZE = 8 * 1024 * 1024  # part size behind the '-2' multipart ETags (as in the V recipe)

FSBITS = 5
FSMAX = 25
BBITS = 32
MASK = 0xFFFFFFFF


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
    """Parse one FITS header at offset -> (cards, duplicates, data_offset, comments).

    The first occurrence of a keyword wins; later duplicates are returned as
    (key, value) pairs. `comments` maps keyword -> card comment text (used for
    the LICENSE card, whose value is the literal 'LICENSE' and whose comment
    carries 'CC0 1.0').
    """
    cards: dict = {}
    comments: dict = {}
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
                return cards, dups, pos, comments
            if text[8:10] == "= " and key not in ("COMMENT", "HISTORY", ""):
                val = parse_value(text[10:])
                if key in cards:
                    dups.append((key, val))
                else:
                    cards[key] = val
                    rest = text[10:]
                    if rest.lstrip().startswith("'"):
                        q = rest.find("'", rest.find("'") + 1)
                        while q != -1 and rest[q + 1:q + 2] == "'":
                            q = rest.find("'", q + 2)
                        rest = rest[q + 1:] if q != -1 else ""
                    comments[key] = rest.split("/", 1)[1].strip() if "/" in rest else ""


def hdu_layout(data: bytes):
    """Return (primary, table, dups, comments, data_off, data_bytes)."""
    primary, _, pos, _ = read_header(data, 0)
    if primary.get("SIMPLE") is not True or primary.get("NAXIS") != 0 or primary.get("EXTEND") is not True:
        raise FitsError("primary HDU is not an empty SIMPLE/EXTEND header")
    table, dups, data_off, comments = read_header(data, pos)
    if table.get("XTENSION") != "BINTABLE":
        raise FitsError("first extension is not a BINTABLE")
    nbytes = int(table["NAXIS1"]) * int(table["NAXIS2"]) + int(table["PCOUNT"])
    return primary, table, dups, comments, data_off, nbytes


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


# ---------------------------------------------------------------- regime
REGIME_EXACT = {
    "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": NY,
    "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
    "ZIMAGE": True, "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": NX, "ZNAXIS2": NY,
    "ZTILE1": NX, "ZTILE2": 1, "ZCMPTYPE": "RICE_1",
    "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 4,
    "TELESCOP": "SDO/HMI", "WAVELNTH": 6173.0, "BUNIT": "Mx/cm^2",
    "CONTENT": "HMI vector component Br", "LICENSE": "LICENSE",
    "CDELT1": 0.5, "CDELT2": 0.5, "CRPIX1": 2048.5, "CRPIX2": 2048.5, "CROTA2": 0.0,
    "CTYPE1": "HPLN-TAN", "CTYPE2": "HPLT-TAN", "CADENCE": 720.0,
    "BLANK": BLANK, "BZERO": 0.0, "BSCALE": 0.01,
}
# Keywords that would change pixel semantics if present.
REGIME_ABSENT = ("ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0", "THEAP", "TFORM2", "ZNAME3")
REQUIRED = ("T_REC", "T_OBS", "QUALITY", "QUAL_ME", "DATAMEDN", "DATAMIN", "DATAMAX", "RSUN_OBS",
            "DATASUM", "CHECKSUM", "INSTRUME", "FILENAME", "SOURCE", "INVNPRCS")


def regime_problems(table: dict, comments: dict | None = None) -> list[str]:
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
    src = str(table.get("SOURCE", ""))
    if not src.startswith("hmi.B_720s["):
        bad.append(f"SOURCE={src!r} (want hmi.B_720s[...])")
    if comments is not None and "CC0" not in comments.get("LICENSE", ""):
        bad.append(f"LICENSE comment {comments.get('LICENSE')!r} lacks CC0")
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
    """S3 ETag: plain MD5 for single-part uploads, md5(concatenated part MD5s)-N otherwise."""
    if not multipart:
        return hashlib.md5(data).hexdigest()
    digests = [hashlib.md5(data[i:i + part_size]).digest() for i in range(0, len(data), part_size)]
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def etag_matches(data: bytes, pinned: str) -> bool:
    return s3_etag(data, "-" in pinned) == pinned


# ---------------------------------------------------------------- Rice (32-bit)
def rice_decode_tile(buf: bytes, nx: int, nblock: int = 32) -> array:
    """Decode one RICE_1 tile of BYTEPIX=4 into array('I') of nx raw uint32 words."""
    if len(buf) < 4:
        raise FitsError("Rice tile shorter than its 4-byte seed")
    lastpix = int.from_bytes(buf[:4], "big")
    nbytes = len(buf) - 4
    nbits_total = nbytes * 8
    bits = bin(int.from_bytes(buf[4:], "big"))[2:].zfill(nbits_total) if nbytes else ""
    out = array("I")
    if out.itemsize != 4:
        raise FitsError("platform array('I') is not 32-bit")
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
                    lastpix = (lastpix - (m >> 1) - 1) & MASK
                else:
                    lastpix = (lastpix + (m >> 1)) & MASK
                append(lastpix)
            p = end
        elif fs > FSMAX:
            raise FitsError(f"invalid Rice block code fs={fs}")
        elif fs == 0:
            for _ in range(n):
                one = find("1", p)
                if one < 0:
                    raise FitsError("Rice stream ended inside a unary code")
                m = one - p
                p = one + 1
                if m & 1:
                    lastpix = (lastpix - (m >> 1) - 1) & MASK
                else:
                    lastpix = (lastpix + (m >> 1)) & MASK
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
                    lastpix = (lastpix - (m >> 1) - 1) & MASK
                else:
                    lastpix = (lastpix + (m >> 1)) & MASK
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
        if n < 4 or n > maxlen or off < 0 or off + n > heap_len:
            raise FitsError(f"bad tile descriptor row {r}: len={n} off={off}")
        out.append((heap_off + off, n))
    return out


def check_container(blob: bytes):
    """Header regime, length, padding and DATASUM; returns (table, dups, comments, data_off)."""
    _, table, dups, comments, data_off, nbytes = hdu_layout(blob)
    probs = regime_problems(table, comments)
    if probs:
        raise FitsError("header regime: " + "; ".join(probs))
    if data_off + padded(nbytes) != len(blob):
        raise FitsError(f"file length {len(blob)} != data end {data_off + padded(nbytes)}")
    if any(blob[data_off + nbytes:]):
        raise FitsError("non-zero bytes in data padding")
    datasum = ones_complement_sum(blob[data_off:data_off + padded(nbytes)])
    if str(datasum) != str(table["DATASUM"]).strip():
        raise FitsError(f"DATASUM mismatch: computed {datasum}, header {table['DATASUM']}")
    return table, dups, comments, data_off


def iter_rows(blob: bytes):
    """Yield (table, None) once, then each decoded row as little-endian int32 bytes.

    Rows are produced one tile at a time so memory stays bounded by one row
    plus the compressed blob.
    """
    table, _, _, data_off = check_container(blob)
    yield table, None
    for off, n in tile_descriptors(blob, data_off, table):
        row = rice_decode_tile(blob[off:off + n], NX)
        if len(row) != NX:
            raise FitsError("decoded row length mismatch")
        if sys.byteorder != "little":
            row.byteswap()
        yield None, row.tobytes()


def decode_frame(blob: bytes):
    """Return (little-endian int32 frame bytes, table cards). Used by the self-test."""
    it = iter_rows(blob)
    table, _ = next(it)
    parts = [r for _, r in it]
    if len(parts) != NY:
        raise FitsError("decoded row count mismatch")
    return b"".join(parts), table
