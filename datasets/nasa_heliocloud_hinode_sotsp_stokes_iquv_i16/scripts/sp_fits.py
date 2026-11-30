#!/usr/bin/env python3
"""Minimal pure-stdlib FITS reader for HAO level-1 Hinode SOT/SP SP3D slit files.

Layout of every pinned file (checked, not assumed):
  primary HDU: SIMPLE, BITPIX 16, NAXIS 3, NAXIS1 112 (wavelength), NAXIS2 384 (slit
  pixel), NAXIS3 4 (Stokes I, Q, U, V), header cards to END, padded to 2880; then
  112*384*4 big-endian int16 values padded to 2880; then one XTENSION 'DUMP' HDU
  (BITPIX 8, NAXIS 1, onboard packet dump) which is not part of the sample.
"""

from __future__ import annotations

import struct

BLOCK = 2880
NX, NY, NS = 112, 384, 4
NVAL = NX * NY * NS
DATA_BYTES = NVAL * 2


# Header regime every pinned slit file must satisfy (fast-mode 384-pixel SP map,
# one onboard compression setting). Keyword meanings: NAOJ "HINODE SOT Level-0 FITS
# Keywords - SP" (SPBSHFT 1 = I halved onboard; BITCOMP1 1 = 16U->12 bit companding of I;
# BITCOMP2 4 = 14.5S->12 of Q/U/V; IMGCOMP 7 = 12-bit JPEG; QTABLE 7 = JPEG quality 65).
REGIME = {
    "BITPIX": 16, "NAXIS": 3, "NAXIS1": NX, "NAXIS2": NY, "NAXIS3": NS,
    "TELESCOP": "HINODE", "INSTRUME": "SOT/SP", "OBS_TYPE": "Level 1: SP IQUV 4D array",
    "WAVE": "6302A", "CTYPE1": "Wavelength", "CTYPE2": "Solar-Y",
    "SPBSHFT": 1, "BITCOMP1": 1, "BITCOMP2": 4, "IMGCOMP1": 7, "IMGCOMP2": 7,
    "QTABLE1": 7, "QTABLE2": 7,
    "SCN_STEP": 1, "SCN_SUM": 2, "CAMSSUM": 2, "CAMPSUM": 1, "CAMGAIN": 2,
    "SPNINT": 2, "EXPTIME": 1.6, "NUM_SIDE": 1,
    "SPCCDIX0": 128, "SPCCDIX1": 895, "SPCCDIY0": 56, "SPCCDIY1": 167,
    "ROISTART": 56, "ROISTOP": 168,
    "SAA": "OUT", "HLZ": "OUT", "PERCENTD": 100.0,
}
FORBIDDEN = ("BZERO", "BSCALE", "BLANK", "NAXIS4")


def regime_problems(cards: dict) -> list[str]:
    probs = [f"{k}={cards.get(k)!r} (want {v!r})" for k, v in REGIME.items() if cards.get(k) != v]
    probs += [f"{k} present" for k in FORBIDDEN if k in cards]
    return probs


def _value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1:end + 2] == "'":
            end = raw.find("'", end + 2)
        if end == -1:
            raise ValueError(f"unterminated string card value: {raw!r}")
        return raw[1:end].replace("''", "'").rstrip()
    if "/" in raw:
        raw = raw.split("/", 1)[0].strip()
    if raw in ("T", "F"):
        return raw == "T"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw.replace("D", "E"))
    except ValueError:
        return raw


def read_header(blob: bytes, offset: int = 0) -> tuple[dict, int]:
    """Parse 80-char cards from offset to END; return (cards, offset of data start)."""
    cards: dict = {}
    pos = offset
    while True:
        if pos + 80 > len(blob):
            raise ValueError("header truncated before END card")
        card = blob[pos:pos + 80]
        pos += 80
        try:
            text = card.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError(f"non-ASCII header card at byte {pos - 80}") from exc
        key = text[:8].rstrip()
        if key == "END":
            break
        if text[8:10] == "= " and key not in ("COMMENT", "HISTORY", ""):
            if key in cards:
                raise ValueError(f"duplicate header keyword {key}")
            cards[key] = _value(text[10:])
    data_start = offset + ((pos - offset + BLOCK - 1) // BLOCK) * BLOCK
    return cards, data_start


def padded(n: int) -> int:
    return ((n + BLOCK - 1) // BLOCK) * BLOCK


def walk(blob: bytes) -> tuple[dict, int, dict]:
    """Return (primary cards, primary data offset, dump-extension cards); check the HDU chain."""
    prim, data_start = read_header(blob, 0)
    if prim.get("SIMPLE") is not True:
        raise ValueError("SIMPLE != T")
    nbytes = abs(int(prim["BITPIX"])) // 8
    for i in range(1, int(prim["NAXIS"]) + 1):
        nbytes *= int(prim[f"NAXIS{i}"])
    ext_start = data_start + padded(nbytes)
    if ext_start >= len(blob):
        raise ValueError("missing DUMP extension after primary data")
    ext, ext_data = read_header(blob, ext_start)
    if ext.get("XTENSION") != "DUMP" or int(ext.get("BITPIX", 0)) != 8 or int(ext.get("NAXIS", -1)) != 1:
        raise ValueError(f"unexpected extension {ext.get('XTENSION')!r}")
    ext_bytes = int(ext["NAXIS1"]) * int(ext.get("GCOUNT", 1)) + int(ext.get("PCOUNT", 0))
    end = ext_data + padded(ext_bytes)
    if end != len(blob):
        raise ValueError(f"file length {len(blob)} != HDU chain end {end}")
    return prim, data_start, ext


def decode_cube(blob: bytes, data_start: int) -> tuple:
    """Big-endian int16 cube in FITS order (wavelength fastest, then slit, then Stokes)."""
    raw = blob[data_start:data_start + DATA_BYTES]
    if len(raw) != DATA_BYTES:
        raise ValueError("primary data truncated")
    return struct.unpack(f">{NVAL}h", raw)
