"""FITS / tile-compressed RICE_1 (32-bit) helpers for the hmi.B_720s info_map recipe.

Pure standard library. Used by check_payload.py, build.py and selftest.py.
verify.py deliberately does NOT import this module: it has its own header
walker, its own checksum routine and a second, byte-wise Rice decoder, so the
emitted samples are re-derived independently. (The decoder is adapted from the
accepted recipe nasa_heliocloud_sdo_hmi_vector_br_i32, which decodes the same
CFITSIO 32-bit Rice layout for hmi.B_720s Br images.)

hmi.B_720s `info_map` segment files are CFITSIO tile-compressed int32 images:
  * empty primary HDU (BITPIX 16, NAXIS 0, EXTEND T);
  * BINTABLE with one 1PB(n) column COMPRESSED_DATA, ZBITPIX 32, ZCMPTYPE RICE_1,
    BLOCKSIZE 32, BYTEPIX 4, one tile per image row (ZTILE1 = ZNAXIS1 = 4096,
    ZTILE2 = 1, so NAXIS2 = ZNAXIS2 = 4096 rows), BLANK -2147483648, no
    BZERO/BSCALE (physical value = stored int32), DATASUM and CHECKSUM.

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

The recipe keeps every decoded int32 word bit-for-bit and stores it as uint32
(two's-complement reinterpretation; BLANK INT_MIN becomes 0x80000000, which is
the documented 'missing data' bit of the info_map word).
"""

from __future__ import annotations

import struct
import sys
from array import array

BLOCK = 2880
CARD = 80
NX = NY = 4096
NPIX = NX * NY
BLANK = -2147483648
MISSING_WORD = 0x80000000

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
    "BLANK": BLANK,
}
# Keywords that would change pixel semantics if present.
REGIME_ABSENT = ("ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0", "THEAP", "TFORM2", "ZNAME3",
                 "ZNAXIS3", "BZERO", "BSCALE")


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


def decode_words(blob: bytes):
    """Return (array('I') of NX*NY native words, row-major FITS order, table cards)."""
    table, tiles = open_segment(blob)
    out = array("I")
    for off, n in tiles:
        row = rice_decode_tile(blob[off:off + n], NX)
        if len(row) != NX:
            raise FitsError("decoded row length mismatch")
        out.extend(row)
    if len(out) != NPIX:
        raise FitsError("decoded pixel count mismatch")
    return out, table


def to_le_bytes(words: array) -> bytes:
    if sys.byteorder != "little":
        words = array("I", words)
        words.byteswap()
    return words.tobytes()


# ---------------------------------------------------------------- semantics
# Documented info_map bits (JSOC sharp.htm 'INFO_MAP' segment, inversion and disambiguation
# sections; Hoeksema et al. 2014):
#   0x80000000 missing data (every off-limb pixel; identical to BLANK INT_MIN reinterpreted)
#   0x40000000 low |B_los| (< 6.2 G)   0x20000000 low V signal   0x10000000 low Q or U signal
#   0x08000000 bad pixel (confid_map criterion #5)
#   0x07000000 VFISV convergence index (sharp.htm prints '0x0[0-6]00000', a 7-digit hex
#              string; read as 0x0N000000, the nibble under the flag bits, which is where the
#              data put it: the only non-zero value seen is 0x02000000)
#   0x00000007 disambiguation class: 0 not disambiguated, 1 weak field not annealed,
#              3 weak field annealed, 7 strong field annealed
# Limb-tagged missing words: the disambiguation step can OR a class into a pixel the inversion
# left as missing data. Seen in 2021-10-01 (19 words 0x80000001, all 0.9..2.7 px inside the
# limb). They are kept verbatim; allowed only as 0x80000000 | class (class in {1,3,7}), only in
# the limb ring R - 4 px <= r <= R + 1 px, and at most MAX_LIMB_TAGGED per image.
DOCUMENTED_MASK = 0xFF000007
LOW3_ALLOWED = (0, 1, 3, 7)
LIMB_TAGGED_ALLOWED = tuple(MISSING_WORD | c for c in (1, 3, 7))
LIMB_RING = (-4.0, 1.0)
MAX_LIMB_TAGGED = 1000
MAX_INNER_MISSING_FRACTION = 0.001
AREA_RATIO_RANGE = (0.998, 1.002)
MAX_MODAL_SHARE = 0.80
MIN_DISTINCT_WORDS = 8


def corner_words(words, nx: int = NX, ny: int = NY) -> set[int]:
    return {words[0], words[nx - 1], words[(ny - 1) * nx], words[ny * nx - 1]}


def word_stats(words, crpix1: float, crpix2: float, cdelt1: float, rsun_obs: float) -> dict:
    """Histogram, per-bit counts and limb-geometry counts of one decoded image.

    Disk centre (zero-based) = (CRPIX1 - 1, CRPIX2 - 1); radius R = RSUN_OBS / CDELT1 px.
    nonmissing_outside: pixels farther than R + 1 px from the centre that are NOT 0x80000000;
    missing_inside: 0x80000000 pixels closer than R - 2 px; inner: pixels closer than R - 2 px.
    """
    import math
    from collections import Counter

    hist = Counter(words)
    cx, cy, R = crpix1 - 1.0, crpix2 - 1.0, rsun_obs / cdelt1
    M = MISSING_WORD
    nonmissing_outside = missing_inside = inner = 0
    ro, ri = R + 1.0, R - 2.0
    for y in range(NY):
        row = words[y * NX:(y + 1) * NX]
        dy = abs(y - cy)
        if dy >= ro:
            nonmissing_outside += NX - row.count(M)
            continue
        h = math.sqrt(ro * ro - dy * dy)
        xl = max(0, min(NX, math.ceil(cx - h)))
        xr = max(0, min(NX, math.floor(cx + h) + 1))
        nonmissing_outside += xl - row[:xl].count(M) + (NX - xr) - row[xr:].count(M)
        if dy < ri:
            h = math.sqrt(ri * ri - dy * dy)
            a = max(0, math.floor(cx - h) + 1)
            b = min(NX, math.ceil(cx + h))
            if b > a:
                inner += b - a
                missing_inside += row[a:b].count(M)
    bits = [0] * 32
    for w, c in hist.items():
        for k in range(32):
            if (w >> k) & 1:
                bits[k] += c
    ondisk = {w: c for w, c in hist.items() if w != M}
    low3: Counter = Counter()
    nibble: Counter = Counter()
    conv: Counter = Counter()
    for w, c in ondisk.items():
        low3[w & 7] += c
        nibble[w >> 28] += c
        conv[(w >> 24) & 7] += c
    missing = hist.get(M, 0)
    modal_word, modal_count = hist.most_common(1)[0]
    # locate every word that has bit 31 plus other bits (rare; searched by value)
    tagged = {w: c for w, c in hist.items() if w & M and w != M}
    tagged_dr: list[float] = []
    for v in sorted(tagged):
        i = -1
        while True:
            try:
                i = words.index(v, i + 1)
            except ValueError:
                break
            y, x = divmod(i, NX)
            tagged_dr.append(math.hypot(x - cx, y - cy) - R)
    return {
        "hist": dict(hist),
        "missing": missing,
        "valid": len(words) - missing,
        "disk_radius_px": R,
        "area_ratio": (len(words) - missing) / (math.pi * R * R),
        "nonmissing_outside": nonmissing_outside,
        "missing_inside": missing_inside,
        "inner": inner,
        "bits": bits,
        "low3_ondisk": dict(low3),
        "top_nibble_ondisk": dict(nibble),
        "conv_index_ondisk": dict(conv),
        "bad_pixel_ondisk": bits[27],
        "corners": sorted(corner_words(words)),
        "modal_word": modal_word,
        "modal_share": modal_count / len(words),
        "distinct": len(hist),
        "min": min(hist),
        "max": max(hist),
        "limb_tagged": sum(tagged.values()),
        "limb_tagged_dr": (min(tagged_dr), max(tagged_dr)) if tagged_dr else None,
        "limb_tagged_out_of_ring": sum(1 for d in tagged_dr if not LIMB_RING[0] <= d <= LIMB_RING[1]),
    }


def word_problems(st: dict) -> list[str]:
    bad = []
    und = sorted(w for w in st["hist"] if w & ~DOCUMENTED_MASK & MASK)
    if und:
        bad.append(f"undocumented bits in words {[hex(w) for w in und[:8]]}")
    odd_missing = sorted(w for w in st["hist"]
                         if w & MISSING_WORD and w != MISSING_WORD and w not in LIMB_TAGGED_ALLOWED)
    if odd_missing:
        bad.append(f"missing bit combined with other bits {[hex(w) for w in odd_missing[:8]]}")
    if st["limb_tagged_out_of_ring"]:
        bad.append(f"{st['limb_tagged_out_of_ring']} limb-tagged missing words outside the limb ring "
                   f"(dr range {st['limb_tagged_dr']})")
    if st["limb_tagged"] > MAX_LIMB_TAGGED:
        bad.append(f"{st['limb_tagged']} limb-tagged missing words (> {MAX_LIMB_TAGGED})")
    odd_low = sorted(set(st["low3_ondisk"]) - set(LOW3_ALLOWED))
    if odd_low:
        bad.append(f"undocumented disambiguation classes {odd_low}")
    if st["nonmissing_outside"]:
        bad.append(f"{st['nonmissing_outside']} non-missing pixels beyond the limb (R + 1 px)")
    if st["missing_inside"] > MAX_INNER_MISSING_FRACTION * max(st["inner"], 1):
        bad.append(f"{st['missing_inside']} missing pixels inside R - 2 px (of {st['inner']})")
    lo, hi = AREA_RATIO_RANGE
    if not lo <= st["area_ratio"] <= hi:
        bad.append(f"valid pixel count / disk area = {st['area_ratio']:.5f}")
    if st["corners"] != [MISSING_WORD]:
        bad.append(f"corner words {[hex(w) for w in st['corners']]}")
    if st["modal_share"] >= MAX_MODAL_SHARE:
        bad.append(f"modal word share {st['modal_share']:.3f}")
    if st["distinct"] < MIN_DISTINCT_WORDS:
        bad.append(f"only {st['distinct']} distinct words")
    return bad
