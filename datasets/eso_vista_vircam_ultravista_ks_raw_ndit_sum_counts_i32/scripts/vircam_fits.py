"""FITS / tile-compressed RICE_1 helpers for raw VISTA/VIRCAM .fits.fz files.

Pure standard library. Used by discover.sh, download.sh (check-prefix,
check-payload) and build.py. verify.py does NOT import this module: it has its
own header walker, checksum routine and a byte-wise integer Rice decoder, so
samples are re-derived independently.

Layout of a raw VIRCAM science file as archived by ESO (dataportal .fits.fz):
  * primary HDU: header only (BITPIX 8, NAXIS 0, EXTEND T) with the ESO
    HIERARCH keywords (DET DIT, DET NDIT, INS FILT1 NAME, DPR CATG, ...);
  * 16 BINTABLE extensions, one per Raytheon VIRGO 2048x2048 HgCdTe detector,
    each a CFITSIO tile-compressed int32 image: ZBITPIX 32, ZNAXIS1 =
    ZNAXIS2 = 2048, ZTILE1 2048, ZTILE2 1 (one tile per image row, so
    NAXIS2 = 2048 rows of a 1PB(n) descriptor), ZCMPTYPE RICE_1, BLOCKSIZE 32,
    BYTEPIX 4, no BZERO/BSCALE/ZQUANTIZ (lossless, physical = stored);
  * the first extension is EXTNAME 'DET1.CHIP1'.

The recipe fetches only the byte prefix [0, extent) where
extent = ext1 header end + padded(NAXIS1*NAXIS2 + PCOUNT): primary HDU plus the
complete DET1.CHIP1 extension.

Rice decoding follows CFITSIO fits_rdecomp (ricecomp.c, 32-bit ints): a 4-byte
big-endian seed, then per block of 32 pixels a 5-bit code fs+1 (fs < 0:
constant block; fs == 25: 32-bit verbatim zigzag differences; else unary
quotient + fs low bits), differences un-zigzagged and accumulated modulo 2**32.
"""

from __future__ import annotations

import hashlib
import re
import sys
from array import array

BLOCK = 2880
CARD = 80
FSBITS = 5
FSMAX = 25
BBITS = 32
NX = 2048
NY = 2048
M32 = 0xFFFFFFFF
PROGRAMMES = ("179.A-2005", "198.A-2003")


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
        if re.fullmatch(r"[+-]?\d+", value):
            return int(value)
        return float(value.replace("D", "E").replace("d", "e"))
    except ValueError:
        return value


def read_header(data: bytes, offset: int):
    """Return (cards, data_offset). HIERARCH keys are stored without 'HIERARCH '.

    The first occurrence of a keyword wins; a duplicated keyword with a
    different value is an error (ambiguous header).
    """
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
                if text[3:].strip():
                    raise FitsError("garbage after END")
                return cards, pos
            if key in ("COMMENT", "HISTORY", ""):
                continue
            if key == "HIERARCH":
                if "=" not in text:
                    continue
                name, raw = text[9:].split("=", 1)
                name = " ".join(name.split())
            elif text[8:10] == "= ":
                name, raw = key, text[10:]
            else:
                continue
            value = parse_value(raw)
            if name in cards and cards[name] != value:
                raise FitsError(f"duplicated keyword {name} with different values")
            cards.setdefault(name, value)


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def primary_problems(p: dict, dp_id: str | None = None) -> list[str]:
    bad = []
    want = {"SIMPLE": True, "BITPIX": 8, "NAXIS": 0, "EXTEND": True, "INSTRUME": "VIRCAM",
            "ESO DET NDIT": 6, "ESO INS FILT1 NAME": "Ks", "ESO DPR CATG": "SCIENCE",
            "ESO DET NCORRS NAME": "Double"}
    for key, w in want.items():
        got = p.get(key)
        ok = (got is w) if isinstance(w, bool) else (got == w and type(got) is type(w))
        if isinstance(w, str):
            ok = isinstance(got, str) and got.strip() == w
        if not ok:
            bad.append(f"primary {key}={got!r} (want {w!r})")
    dit = p.get("ESO DET DIT")
    if not isinstance(dit, (int, float)) or isinstance(dit, bool) or abs(float(dit) - 10.0) > 1e-6:
        bad.append(f"primary ESO DET DIT={dit!r} (want 10.0)")
    prog = p.get("ESO OBS PROG ID")
    if not (isinstance(prog, str) and prog.startswith(PROGRAMMES)):
        bad.append(f"primary ESO OBS PROG ID={prog!r} (want {PROGRAMMES} UltraVISTA)")
    if dp_id is not None and p.get("ARCFILE") != dp_id + ".fits":
        bad.append(f"primary ARCFILE={p.get('ARCFILE')!r} (want {dp_id}.fits)")
    return bad


EXT_EXACT = {
    "XTENSION": "BINTABLE", "BITPIX": 8, "NAXIS": 2, "NAXIS1": 8, "NAXIS2": NY, "GCOUNT": 1,
    "TFIELDS": 1, "TTYPE1": "COMPRESSED_DATA", "ZIMAGE": True, "ZTENSION": "IMAGE", "ZBITPIX": 32,
    "ZNAXIS": 2, "ZNAXIS1": NX, "ZNAXIS2": NY, "ZTILE1": NX, "ZTILE2": 1, "ZCMPTYPE": "RICE_1",
    "ZNAME1": "BLOCKSIZE", "ZVAL1": 32, "ZNAME2": "BYTEPIX", "ZVAL2": 4, "EXTNAME": "DET1.CHIP1",
    "ESO DET CHIP NO": 1, "ESO DET NDIT": 6, "ESO DET CHIP NX": NX, "ESO DET CHIP NY": NY,
}
EXT_ABSENT = ("BZERO", "BSCALE", "BLANK", "ZSCALE", "ZZERO", "ZBLANK", "ZQUANTIZ", "ZDITHER0",
              "THEAP", "TFORM2", "ZNAME3", "ZNAXIS3", "ZTILE3", "TZERO1", "TSCAL1")


def ext_problems(t: dict) -> list[str]:
    bad = []
    for key, w in EXT_EXACT.items():
        got = t.get(key)
        if isinstance(w, str):
            ok = isinstance(got, str) and got.strip() == w
        elif isinstance(w, bool):
            ok = got is w
        else:
            ok = _is_int(got) and got == w
        if not ok:
            bad.append(f"ext1 {key}={got!r} (want {w!r})")
    for key in EXT_ABSENT:
        if key in t:
            bad.append(f"ext1 unexpected keyword {key}")
    dit = t.get("ESO DET DIT")
    if not isinstance(dit, (int, float)) or isinstance(dit, bool) or abs(float(dit) - 10.0) > 1e-6:
        bad.append(f"ext1 ESO DET DIT={dit!r} (want 10.0)")
    tform = str(t.get("TFORM1", "")).strip()
    if not re.fullmatch(r"1PB\(\d+\)", tform):
        bad.append(f"ext1 TFORM1={tform!r} (want 1PB(n))")
    if not _is_int(t.get("PCOUNT")) or t["PCOUNT"] <= 0:
        bad.append(f"ext1 PCOUNT={t.get('PCOUNT')!r}")
    for key in ("DATASUM", "ZDATASUM"):
        v = t.get(key)
        if not (isinstance(v, str) and v.strip().isdigit()):
            bad.append(f"ext1 missing/invalid {key}={v!r}")
    return bad


def layout(prefix: bytes, dp_id: str | None = None):
    """Parse the primary + ext1 headers; return a dict of facts or raise FitsError."""
    if not prefix.startswith(b"SIMPLE  =                    T"):
        raise FitsError("not a FITS file")
    p, d0 = read_header(prefix, 0)
    t, d1 = read_header(prefix, d0)
    bad = primary_problems(p, dp_id) + ext_problems(t)
    if bad:
        raise FitsError("; ".join(bad))
    table_bytes = t["NAXIS1"] * t["NAXIS2"]
    extent = d1 + padded(table_bytes + t["PCOUNT"])
    return {
        "primary": p, "ext": t, "primary_end": d0, "header_end": d1,
        "table_bytes": table_bytes, "pcount": t["PCOUNT"], "extent": extent,
        "header_sha256": hashlib.sha256(prefix[:d1]).hexdigest(),
    }


# ---------------------------------------------------------------- checksums
def ones_complement_sum(buf, start: int = 0) -> int:
    """FITS 32-bit ones-complement checksum of big-endian words (buf length % 4 == 0)."""
    if len(buf) % 4:
        raise FitsError("checksum buffer is not word aligned")
    words = array("I")
    if words.itemsize != 4:
        raise FitsError("platform array('I') is not 32-bit")
    words.frombytes(bytes(buf))
    if sys.byteorder == "little":
        words.byteswap()
    total = start + sum(words)
    while total >> 32:
        total = (total & M32) + (total >> 32)
    return total


def check_payload(blob: bytes, dp_id: str | None = None) -> dict:
    """Header regime + exact extent + DATASUM of the compressed table + HDU CHECKSUM."""
    lay = layout(blob, dp_id)
    if len(blob) != lay["extent"]:
        raise FitsError(f"payload is {len(blob)} bytes, extent is {lay['extent']}")
    d1 = lay["header_end"]
    data = blob[d1:lay["extent"]]
    pad = data[lay["table_bytes"] + lay["pcount"]:]
    if pad.strip(b"\x00"):
        raise FitsError("non-zero data padding")
    datasum = ones_complement_sum(data)
    if str(datasum) != lay["ext"]["DATASUM"].strip():
        raise FitsError(f"DATASUM mismatch: computed {datasum}, header {lay['ext']['DATASUM']}")
    hdu = ones_complement_sum(blob[lay["primary_end"]:lay["extent"]])
    if "CHECKSUM" in lay["ext"] and hdu != M32:
        raise FitsError(f"ext1 CHECKSUM does not verify (sum {hdu:#x})")
    lay["datasum_ok"] = True
    lay["checksum_ok"] = "CHECKSUM" in lay["ext"]
    return lay


# ---------------------------------------------------------------- Rice
def rice_decode_tile(buf: bytes, nx: int, nblock: int = 32) -> array:
    """Decode one RICE_1 BYTEPIX=4 tile into nx signed 32-bit values (array('i'))."""
    if len(buf) < 4:
        raise FitsError("Rice tile shorter than its 4-byte seed")
    lastpix = int.from_bytes(buf[:4], "big")
    nbytes = len(buf) - 4
    nbits_total = nbytes * 8
    bits = format(int.from_bytes(buf[4:], "big"), f"0{nbits_total}b") if nbytes else ""
    out = array("I")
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
                lastpix = (lastpix - (m >> 1) - 1 if m & 1 else lastpix + (m >> 1)) & M32
                append(lastpix)
            p = end
        elif fs > FSMAX:
            raise FitsError(f"Rice block code fs={fs} above FSMAX")
        elif fs == 0:
            for _ in range(n):
                one = find("1", p)
                if one < 0:
                    raise FitsError("Rice stream ended inside a unary code")
                m = one - p
                p = one + 1
                lastpix = (lastpix - (m >> 1) - 1 if m & 1 else lastpix + (m >> 1)) & M32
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
                lastpix = (lastpix - (m >> 1) - 1 if m & 1 else lastpix + (m >> 1)) & M32
                append(lastpix)
        i = imax
    if (p + 7) // 8 != nbytes:
        raise FitsError(f"Rice tile length mismatch: used {p} bits of {nbytes} bytes")
    signed = array("i")
    signed.frombytes(out.tobytes())
    return signed


def decode_chip1(blob: bytes, dp_id: str | None = None):
    """Return (lay, image array('i') of NX*NY values in FITS order) after full checks.

    Also verifies ZDATASUM (checksum of the uncompressed big-endian image).
    """
    lay = check_payload(blob, dp_id)
    d1 = lay["header_end"]
    heap = d1 + lay["table_bytes"]
    heap_end = heap + lay["pcount"]
    desc = array("i")
    desc.frombytes(blob[d1:heap])
    if sys.byteorder == "little":
        desc.byteswap()
    maxlen = int(lay["ext"]["TFORM1"].strip()[4:-1])
    image = array("i")
    prev_end = heap
    for row in range(NY):
        nelem, off = desc[2 * row], desc[2 * row + 1]
        if nelem <= 0 or nelem > maxlen or off < 0 or heap + off + nelem > heap_end:
            raise FitsError(f"row {row}: bad descriptor ({nelem}, {off})")
        start = heap + off
        if start != prev_end:
            raise FitsError(f"row {row}: heap not contiguous in row order")
        prev_end = start + nelem
        image.extend(rice_decode_tile(blob[start:prev_end], NX))
    if prev_end != heap_end:
        raise FitsError(f"heap has {heap_end - prev_end} unreferenced trailing bytes")
    be = array("i", image)
    if sys.byteorder == "little":
        be.byteswap()
    zsum = ones_complement_sum(be.tobytes())
    if str(zsum) != lay["ext"]["ZDATASUM"].strip():
        raise FitsError(f"ZDATASUM mismatch: decoded image sums to {zsum}, header {lay['ext']['ZDATASUM']}")
    lay["zdatasum_ok"] = True
    return lay, image


def header_facts(lay: dict) -> dict:
    p, t = lay["primary"], lay["ext"]
    return {
        "date_obs": p.get("DATE-OBS"), "prog_id": p.get("ESO OBS PROG ID"),
        "object": p.get("OBJECT"), "ob_name": p.get("ESO OBS NAME"),
        "airmass_start": p.get("ESO TEL AIRM START"), "chip_id": t.get("ESO DET CHIP ID"),
        "datasum": t.get("DATASUM"), "zdatasum": t.get("ZDATASUM"),
        "header_end": lay["header_end"], "extent": lay["extent"], "pcount": lay["pcount"],
        "header_sha256": lay["header_sha256"],
    }


def main(argv: list[str]) -> int:
    """CLI: check-prefix <file> <dp_id> | check-payload <file> <dp_id>; prints key=value facts."""
    if len(argv) != 3 or argv[0] not in ("check-prefix", "check-payload"):
        print("usage: vircam_fits.py check-prefix|check-payload <file> <dp_id>", file=sys.stderr)
        return 2
    blob = open(argv[1], "rb").read()
    try:
        lay = layout(blob, argv[2]) if argv[0] == "check-prefix" else check_payload(blob, argv[2])
    except FitsError as exc:
        print(f"REJECT {argv[2]}: {exc}", file=sys.stderr)
        return 1
    f = header_facts(lay)
    print("\t".join(f"{k}={'' if v is None else str(v).replace(chr(9), ' ')}" for k, v in f.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
