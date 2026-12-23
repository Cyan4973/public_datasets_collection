#!/usr/bin/env python3
"""Shared helpers for the JWST NIRCam LW i2d CON recipe (discover, download check, build).

Pure standard library. verify.py deliberately does NOT import this module.

- FITS header parsing over sparse byte pieces fetched with HTTP Range requests
- HDU walk by EXTNAME (PRIMARY, then extensions until CON and HDRTAB are found), every next
  header offset = header offset + header length + data length padded to 2,880
- regime assertions on the primary, CON and HDRTAB headers
- CON decode: big-endian two's-complement int32 (no BZERO) -> little-endian int32
"""
from __future__ import annotations

import array
import csv
import re
import sys
from pathlib import Path

DATASET_ID = "mast_jwst_nircam_lw_i2d_context_bitmask_i32"
SERIES_ID = "nircam_lw_i2d_con_context_bitmask_i32"
BLOCK = 2880
CARD = 80
MIN_INPUTS = 17           # max context word must exceed 0xFFFF
MAX_INPUTS = 32           # one CON plane (NAXIS3 = 1)
MAX_CON_BYTES = 50_000_000  # per-sample ceiling; larger mosaics are skipped, never tiled
MAX_ONE_VALUE_FRACTION = 0.95

LW_FILTER_RE = re.compile(r"^F(2[5-9]\d|[34]\d\d)[WMN]2?$")
LW_PUPILS = ("CLEAR", "F323N", "F405N", "F466N", "F470N")
MODULES = ("MULTIPLE",)  # both LW detectors: identical detector-to-bit structure

PRIMARY_REQUIRED = {
    "SIMPLE": "T",
    "NAXIS": "0",
    "TELESCOP": "JWST",
    "INSTRUME": "NIRCAM",
    "DATAMODL": "ImageModel",
    "EXP_TYPE": "NRC_IMAGE",
    "CHANNEL": "LONG",
    "SUBARRAY": "FULL",
    "S_RESAMP": "COMPLETE",
}
CON_REQUIRED = {"XTENSION": "IMAGE", "EXTNAME": "CON", "BITPIX": "32", "NAXIS": "3",
                "NAXIS3": "1", "PCOUNT": "0", "GCOUNT": "1"}
SCI_REQUIRED = {"XTENSION": "IMAGE", "EXTNAME": "SCI", "BITPIX": "-32", "NAXIS": "2"}
HDRTAB_REQUIRED = {"XTENSION": "BINTABLE", "EXTNAME": "HDRTAB", "BITPIX": "8", "NAXIS": "2"}

_KEY_RE = re.compile(r"^[A-Z0-9_-]{1,8}$")


class I2DError(Exception):
    pass


def _card_value(text: str) -> str:
    raw = text[10:]
    stripped = raw.lstrip()
    if stripped.startswith("'"):
        out = []
        i = 1
        while i < len(stripped):
            ch = stripped[i]
            if ch == "'":
                if i + 1 < len(stripped) and stripped[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        return "".join(out).rstrip()
    value = raw.split("/", 1)[0].strip()
    if re.fullmatch(r"[+-]?\d+\.0*", value):
        value = value.split(".", 1)[0].lstrip("+")
    return value


def parse_header(buf, offset: int = 0) -> tuple[dict[str, str], int]:
    """Parse one FITS header starting at `offset` of `buf`; return (cards, padded length)."""
    cards: dict[str, str] = {}
    pos = offset
    limit = len(buf)
    while pos + CARD <= limit:
        card = bytes(buf[pos:pos + CARD])
        pos += CARD
        if any(b < 32 or b > 126 for b in card):
            raise I2DError(f"non-printable byte in header card at offset {pos - CARD}")
        text = card.decode("ascii")
        if text.rstrip() == "END":
            length = (pos - offset + BLOCK - 1) // BLOCK * BLOCK
            if offset + length > limit:
                raise I2DError("header padding runs past the fetched bytes")
            if bytes(buf[pos:offset + length]).strip(b" "):
                raise I2DError("non-blank bytes after END card")
            return cards, length
        if text[8:10] != "= ":
            continue
        key = text[:8].rstrip()
        if _KEY_RE.match(key):
            cards.setdefault(key, _card_value(text))
    raise I2DError(f"no END card within the fetched bytes for header at offset {offset}")


def data_length(cards: dict[str, str]) -> int:
    naxis = int(cards["NAXIS"])
    if naxis == 0:
        return 0
    count = 1
    for axis in range(1, naxis + 1):
        count *= int(cards[f"NAXIS{axis}"])
    return abs(int(cards["BITPIX"])) // 8 * int(cards.get("GCOUNT", "1")) * (int(cards.get("PCOUNT", "0")) + count)


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def _require(cards: dict, required: dict, what: str) -> None:
    for key, want in required.items():
        if cards.get(key) != want:
            raise I2DError(f"{what} {key}={cards.get(key)!r}, required {want!r}")


def check_primary(primary: dict, filename: str | None = None) -> None:
    _require(primary, PRIMARY_REQUIRED, "primary")
    if not LW_FILTER_RE.match(primary.get("FILTER", "")):
        raise I2DError(f"FILTER {primary.get('FILTER')!r} is not a NIRCam LW filter")
    if primary.get("PUPIL") not in LW_PUPILS:
        raise I2DError(f"PUPIL {primary.get('PUPIL')!r} is not a direct-imaging LW pupil element")
    if primary.get("MODULE") not in MODULES:
        raise I2DError(f"MODULE {primary.get('MODULE')!r}")
    if primary.get("CORONMSK", "NONE") not in ("NONE", ""):
        raise I2DError(f"CORONMSK {primary.get('CORONMSK')!r}")
    if filename is not None and primary.get("FILENAME") != filename:
        raise I2DError(f"FILENAME {primary.get('FILENAME')!r} != {filename!r}")


def check_con(cards: dict, sci: dict) -> None:
    _require(cards, CON_REQUIRED, "CON")
    for key in ("BZERO", "BSCALE", "BLANK"):
        if key in cards:
            raise I2DError(f"CON declares {key}={cards[key]!r}")
    if (cards["NAXIS1"], cards["NAXIS2"]) != (sci["NAXIS1"], sci["NAXIS2"]):
        raise I2DError("CON plane shape differs from SCI")


class Pieces:
    """Sparse view of a remote file: {offset: bytes}."""

    def __init__(self, pieces: dict[int, bytes]):
        self.pieces = dict(sorted(pieces.items()))

    def view(self, offset: int) -> memoryview:
        best = None
        for start, data in self.pieces.items():
            if start <= offset < start + len(data):
                if best is None or start + len(data) > best[0] + len(best[1]):
                    best = (start, data)
        if best is None:
            raise I2DError(f"no fetched piece covers offset {offset}")
        return memoryview(best[1])[offset - best[0]:]


def _header_at(pieces: Pieces, offset: int) -> tuple[dict[str, str], int]:
    view = pieces.view(offset)
    try:
        return parse_header(view, 0)
    except I2DError as exc:
        if "no END card" in str(exc) or "padding runs past" in str(exc):
            raise I2DError(f"header incomplete at offset {offset} fetched {len(view)}") from None
        raise


def walk(pieces: Pieces, filename: str | None = None, max_hdus: int = 12) -> dict:
    """Walk the HDU chain by EXTNAME until CON and HDRTAB have been seen.

    Returns {"primary": cards, "hdus": [{extname, header_offset, header_len, data_offset,
    data_len, cards}], "sci": hdu, "con": hdu, "hdrtab": hdu}.
    """
    primary, plen = _header_at(pieces, 0)
    check_primary(primary, filename)
    out = {"primary": primary, "primary_len": plen, "hdus": []}
    offset = plen
    for _ in range(max_hdus):
        cards, hlen = _header_at(pieces, offset)
        dlen = data_length(cards)
        name = cards.get("EXTNAME", "")
        hdu = {"extname": name, "header_offset": offset, "header_len": hlen,
               "data_offset": offset + hlen, "data_len": dlen, "cards": cards}
        out["hdus"].append(hdu)
        key = name.lower()
        if key in ("sci", "con", "hdrtab"):
            if key in out:
                raise I2DError(f"duplicate {name} extension")
            out[key] = hdu
        if "con" in out and "hdrtab" in out:
            break
        offset += hlen + padded(dlen)
    else:
        raise I2DError("CON/HDRTAB not found within the first HDUs")
    if "sci" not in out:
        raise I2DError("no SCI extension before HDRTAB")
    _require(out["sci"]["cards"], SCI_REQUIRED, "SCI")
    check_con(out["con"]["cards"], out["sci"]["cards"])
    _require(out["hdrtab"]["cards"], HDRTAB_REQUIRED, "HDRTAB")
    con = out["con"]
    n1, n2 = int(con["cards"]["NAXIS1"]), int(con["cards"]["NAXIS2"])
    if con["data_len"] != n1 * n2 * 4:
        raise I2DError("CON data length != NAXIS1*NAXIS2*4")
    out["inputs"] = int(out["hdrtab"]["cards"]["NAXIS2"])
    out["naxis1"], out["naxis2"] = n1, n2
    return out


def check_selection(layout: dict) -> None:
    n = layout["inputs"]
    if not MIN_INPUTS <= n <= MAX_INPUTS:
        raise I2DError(f"HDRTAB input count {n} outside [{MIN_INPUTS}, {MAX_INPUTS}]")
    if layout["con"]["data_len"] > MAX_CON_BYTES:
        raise I2DError(f"CON plane {layout['con']['data_len']} bytes > ceiling {MAX_CON_BYTES}")


def be_to_le_int32(raw: bytes) -> bytes:
    """Big-endian two's-complement int32 -> little-endian int32 bytes (value-preserving)."""
    if len(raw) % 4:
        raise I2DError("CON data length is not a multiple of 4")
    arr = array.array("i")
    if arr.itemsize != 4:
        raise I2DError("platform int is not 4 bytes")
    arr.frombytes(raw)
    if sys.byteorder == "little":
        arr.byteswap()
    # arr now holds native values; emit little-endian.
    if sys.byteorder == "big":
        arr.byteswap()
    return arr.tobytes()


def stats_int32_le(data: bytes, n_inputs: int) -> dict:
    """Value statistics of a little-endian int32 CON plane."""
    arr = array.array("i")
    arr.frombytes(data)
    if sys.byteorder == "big":
        arr.byteswap()
    counts: dict[int, int] = {}
    for v in arr:
        counts[v] = counts.get(v, 0) + 1
    total = len(arr)
    allowed = (1 << n_inputs) - 1 if n_inputs < 32 else 0xFFFFFFFF
    union = 0
    for v in counts:
        union |= v & 0xFFFFFFFF
    top_value, top_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "value_count": total,
        "min": min(counts),
        "max": max(counts),
        "max_unsigned": max(v & 0xFFFFFFFF for v in counts),
        "distinct": len(counts),
        "zero_fraction": counts.get(0, 0) / total,
        "nonzero_fraction": 1.0 - counts.get(0, 0) / total,
        "top_value": top_value,
        "top_fraction": top_count / total,
        "bits_used": bin(union).count("1"),
        "highest_bit": union.bit_length() - 1,
        "out_of_range_bits": bool(union & ~allowed & 0xFFFFFFFF),
    }


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))
