"""FITS / tile-compressed RICE_1 (32-bit) helpers for the hmi.ME_720s_fd10 src_continuum recipe.

Pure standard library. Used by check_payload.py, build.py and selftest.py.
verify.py deliberately does NOT import this module: it has its own header
walker, its own checksum routine and a second, byte-wise Rice decoder, so the
emitted samples are re-derived independently. (The decoder is adapted from the
accepted recipe jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32, which decodes
the same CFITSIO 32-bit Rice layout written by the same HMI vector pipeline.)

hmi.ME_720s_fd10 `src_continuum` segment files are CFITSIO tile-compressed int32 images:
  * empty primary HDU (BITPIX 16, NAXIS 0, EXTEND T);
  * BINTABLE with one 1PB(n) column COMPRESSED_DATA, ZBITPIX 32, ZCMPTYPE RICE_1,
    BLOCKSIZE 32, BYTEPIX 4, one tile per image row (ZTILE1 = ZNAXIS1 = 4096,
    ZTILE2 = 1, so NAXIS2 = ZNAXIS2 = 4096 rows), BLANK -2147483648,
    BZERO 0, BSCALE 0.1 (physical S0 in DN/s = 0.1 * stored code), DATASUM and
    CHECKSUM.

Rice decoding follows CFITSIO fits_rdecomp (ricecomp.c, 4-byte-pixel variant):
  * each tile starts with the first pixel as a 4-byte big-endian integer;
  * then, per block of 32 pixels (the last block of a row may be shorter), a
    5-bit code fs+1:
      fs < 0   -> every pixel of the block equals the previous pixel;
      fs == 25 -> each zigzag-mapped difference is stored verbatim in 32 bits;
      else     -> unary quotient (zeros ended by a one bit) then fs low bits;
  * the mapped difference m is un-zigzagged (even -> m >> 1, odd -> ~(m >> 1))
    and accumulated onto the previous pixel modulo 2**32;
  * the encoder flushes to a byte boundary, so a valid tile is consumed to
    within its final byte.

The recipe keeps every decoded int32 code bit-for-bit (BSCALE is NOT applied;
BLANK INT_MIN stays in place).
"""

from __future__ import annotations

import math
import struct
import sys
from array import array

BLOCK = 2880
CARD = 80
NX = NY = 4096
NPIX = NX * NY
BLANK = -2147483648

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
    """Return (cards, data_offset) of the FITS header at offset (first keyword wins)."""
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
    "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": NY,
    "GCOUNT": 1, "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA",
    "ZIMAGE": True, "ZBITPIX": 32, "ZNAXIS": 2, "ZNAXIS1": NX, "ZNAXIS2": NY,
    "ZTILE1": NX, "ZTILE2": 1, "ZCMPTYPE": "RICE_1",
    "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 4,
    "BLANK": BLANK, "BZERO": 0.0, "BSCALE": 0.1,
}
# Keywords that would change pixel semantics if present.
REGIME_ABSENT = ("ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0", "THEAP", "TFORM2", "ZNAME3",
                 "ZNAXIS3")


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
    v = table.get("PCOUNT")
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        bad.append(f"PCOUNT={v!r}")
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


# ---------------------------------------------------------------- Rice (32-bit)
def rice_decode_tile(buf: bytes, nx: int, nblock: int = 32) -> array:
    """Decode one RICE_1 BYTEPIX=4 tile into array('I') of nx raw uint32 words."""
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


def open_segment(blob: bytes):
    """Validate the container (layout, regime, padding, DATASUM, HDU CHECKSUM).

    Returns (table_cards, tile list [(abs_offset, length)]).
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
    nbytes = 8 * NY + int(table["PCOUNT"])
    if data_off + padded(nbytes) != len(blob):
        raise FitsError(f"file length {len(blob)} != data end {data_off + padded(nbytes)}")
    if any(blob[data_off + nbytes:]):
        raise FitsError("non-zero bytes in data padding")
    datasum = ones_complement_sum(blob[data_off:])
    if str(datasum) != str(table["DATASUM"]).strip():
        raise FitsError(f"DATASUM mismatch: computed {datasum}, header {table['DATASUM']}")
    if ones_complement_sum(blob[pos:]) != 0xFFFFFFFF:
        raise FitsError("HDU CHECKSUM does not sum to -0")
    descs = struct.unpack(f">{2 * NY}i", blob[data_off:data_off + 8 * NY])
    heap = data_off + 8 * NY
    heap_len = int(table["PCOUNT"])
    maxlen = int(str(table["TFORM1"]).strip()[4:-1])
    tiles = []
    for r in range(NY):
        n, off = descs[2 * r], descs[2 * r + 1]
        if n < 4 or n > maxlen or off < 0 or off + n > heap_len:
            raise FitsError(f"bad tile descriptor row {r}: len={n} off={off}")
        tiles.append((heap + off, n))
    return table, tiles


def decode_codes(blob: bytes):
    """Return (array('i') of NX*NY signed int32 codes, row-major FITS order, table cards)."""
    table, tiles = open_segment(blob)
    out = array("I")
    for off, n in tiles:
        row = rice_decode_tile(blob[off:off + n], NX)
        if len(row) != NX:
            raise FitsError("decoded row length mismatch")
        out.extend(row)
    if len(out) != NPIX:
        raise FitsError("decoded pixel count mismatch")
    codes = array("i")
    if codes.itemsize != 4:
        raise FitsError("platform array('i') is not 32-bit")
    codes.frombytes(out.tobytes())   # two's-complement reinterpretation, same bytes
    return codes, table


def to_le_bytes(codes: array) -> bytes:
    if sys.byteorder != "little":
        codes = array(codes.typecode, codes)
        codes.byteswap()
    return codes.tobytes()


# ---------------------------------------------------------------- semantics
# Missing-value policy (shared with verify.py, which re-implements it independently):
#   BLANK (INT_MIN) is the off-limb fill of the full-disk inversion and is kept verbatim.
#   * no non-BLANK pixel farther than R + 1 px from (CRPIX1 - 1, CRPIX2 - 1), R = RSUN_OBS / CDELT1;
#   * BLANK pixels closer than R - 2 px <= 0.1% of that inner disk;
#   * valid (non-BLANK) count / (pi R^2) in [0.998, 1.002];
#   * |valid - INVNPRCS| <= 0.1% of INVNPRCS (INVNPRCS = pixels processed by VFISV, a record keyword);
#   * the four corners are BLANK;
#   * non-BLANK codes <= 0 (non-physical S0) at most 0.1% of the valid pixels;
#   * non-degenerate: >= 10,000 distinct on-disk codes, BLANK share < 0.80,
#     >= 25% of on-disk codes above 65535 (the series uses the upper bytes).
LIMB_OUTER = 1.0
LIMB_INNER = 2.0
MAX_INNER_BLANK_FRACTION = 0.001
AREA_RATIO_RANGE = (0.998, 1.002)
MAX_INVNPRCS_DEVIATION = 0.001
MAX_NONPOSITIVE_FRACTION = 0.001
MIN_DISTINCT_ONDISK = 10_000
MAX_BLANK_SHARE = 0.80
MIN_ABOVE_U16_SHARE = 0.25


def code_stats(codes, crpix1: float, crpix2: float, cdelt1: float, rsun_obs: float) -> dict:
    """Limb-geometry and value statistics of one decoded image (signed int32 codes)."""
    cx, cy, R = crpix1 - 1.0, crpix2 - 1.0, rsun_obs / cdelt1
    B = BLANK
    nonblank_outside = blank_inside = inner = 0
    ro, ri = R + LIMB_OUTER, R - LIMB_INNER
    distinct: set = set()
    vmin, vmax = None, None
    total = 0
    above = 0
    nonpos = 0
    blank = 0
    for y in range(NY):
        row = codes[y * NX:(y + 1) * NX]
        nb = row.count(B)
        blank += nb
        dy = abs(y - cy)
        if dy >= ro:
            nonblank_outside += NX - nb
        else:
            h = math.sqrt(ro * ro - dy * dy)
            xl = max(0, min(NX, math.ceil(cx - h)))
            xr = max(0, min(NX, math.floor(cx + h) + 1))
            nonblank_outside += xl - row[:xl].count(B) + (NX - xr) - row[xr:].count(B)
            if dy < ri:
                h = math.sqrt(ri * ri - dy * dy)
                a = max(0, math.floor(cx - h) + 1)
                b = min(NX, math.ceil(cx + h))
                if b > a:
                    inner += b - a
                    blank_inside += row[a:b].count(B)
        if nb == NX:
            continue
        vals = [v for v in row if v != B] if nb else row.tolist()
        distinct.update(vals)
        lo, hi = min(vals), max(vals)
        vmin = lo if vmin is None or lo < vmin else vmin
        vmax = hi if vmax is None or hi > vmax else vmax
        total += sum(vals)
        above += sum(1 for v in vals if v > 65535)
        if lo <= 0:
            nonpos += sum(1 for v in vals if v <= 0)
    valid = NPIX - blank
    corners = {codes[0], codes[NX - 1], codes[(NY - 1) * NX], codes[NY * NX - 1]}
    return {
        "blank": blank,
        "valid": valid,
        "disk_radius_px": R,
        "area_ratio": valid / (math.pi * R * R),
        "nonblank_outside": nonblank_outside,
        "blank_inside": blank_inside,
        "inner": inner,
        "corners_blank": corners == {B},
        "min": vmin,
        "max": vmax,
        "mean": (total / valid) if valid else None,
        "distinct": len(distinct),
        "above_u16": above,
        "above_u16_share": (above / valid) if valid else 0.0,
        "nonpositive": nonpos,
        "blank_share": blank / NPIX,
    }


def code_problems(st: dict, invnprcs: int | None = None) -> list[str]:
    bad = []
    if st["nonblank_outside"]:
        bad.append(f"{st['nonblank_outside']} non-BLANK pixels beyond the limb (R + 1 px)")
    if st["blank_inside"] > MAX_INNER_BLANK_FRACTION * max(st["inner"], 1):
        bad.append(f"{st['blank_inside']} BLANK pixels inside R - 2 px (of {st['inner']})")
    lo, hi = AREA_RATIO_RANGE
    if not lo <= st["area_ratio"] <= hi:
        bad.append(f"valid pixel count / disk area = {st['area_ratio']:.5f}")
    if invnprcs is not None and abs(st["valid"] - invnprcs) > MAX_INVNPRCS_DEVIATION * invnprcs:
        bad.append(f"valid pixel count {st['valid']} differs from INVNPRCS {invnprcs}")
    if not st["corners_blank"]:
        bad.append("corner pixels are not BLANK")
    if st["nonpositive"] > MAX_NONPOSITIVE_FRACTION * max(st["valid"], 1):
        bad.append(f"{st['nonpositive']} non-positive on-disk codes")
    if st["distinct"] < MIN_DISTINCT_ONDISK:
        bad.append(f"only {st['distinct']} distinct on-disk codes")
    if st["blank_share"] >= MAX_BLANK_SHARE:
        bad.append(f"BLANK share {st['blank_share']:.3f}")
    if st["above_u16_share"] < MIN_ABOVE_U16_SHARE:
        bad.append(f"only {st['above_u16_share']:.3f} of on-disk codes exceed 65535")
    return bad
