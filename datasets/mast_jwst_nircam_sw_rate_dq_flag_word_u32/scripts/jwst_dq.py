#!/usr/bin/env python3
"""Shared helpers for the JWST NIRCam SW rate DQ recipe (discover, download check, build).

Pure standard library. verify.py deliberately does NOT import this module.

- FITS header parsing over sparse byte pieces fetched with HTTP Range requests
- HDU walk PRIMARY -> SCI -> ERR -> DQ with offsets computed from the cards (never hard-coded)
- regime assertions on the primary and DQ headers
- DQ decode: big-endian int32 with BZERO = 2**31 -> little-endian uint32
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

DATASET_ID = "mast_jwst_nircam_sw_rate_dq_flag_word_u32"
SERIES_ID = "nircam_sw_full_rate_dq_flag_word_u32"
BLOCK = 2880
CARD = 80
NPIX = 2048
DQ_BYTES = NPIX * NPIX * 4
MAX_ZERO_FRACTION = 0.92

SW_DETECTORS = ("NRCA1", "NRCA2", "NRCA3", "NRCA4", "NRCB1", "NRCB2", "NRCB3", "NRCB4")
# Pupil-wheel elements that keep a plain direct image in the SW channel; weak lenses
# (WLP8/WLM8), dispersed Hartmann sensors, coronagraph masks and FLAT are excluded.
SW_PUPILS = ("CLEAR", "F162M", "F164N")

PRIMARY_REQUIRED = {
    "SIMPLE": "T",
    "NAXIS": "0",
    "TELESCOP": "JWST",
    "INSTRUME": "NIRCAM",
    "DATAMODL": "ImageModel",
    "EXP_TYPE": "NRC_IMAGE",
    "CHANNEL": "SHORT",
    "SUBARRAY": "FULL",
    "SUBSTRT1": "1",
    "SUBSTRT2": "1",
    "SUBSIZE1": "2048",
    "SUBSIZE2": "2048",
}
IMAGE_REQUIRED = {"XTENSION": "IMAGE", "NAXIS": "2", "NAXIS1": "2048", "NAXIS2": "2048",
                  "PCOUNT": "0", "GCOUNT": "1"}
SCI_REQUIRED = {"EXTNAME": "SCI", "BITPIX": "-32"}
ERR_REQUIRED = {"EXTNAME": "ERR", "BITPIX": "-32"}
DQ_REQUIRED = {"EXTNAME": "DQ", "BITPIX": "32", "BZERO": "2147483648", "BSCALE": "1"}

_KEY_RE = re.compile(r"^[A-Z0-9_-]{1,8}$")
_XOR80 = bytes(b ^ 0x80 for b in range(256))


class DQError(Exception):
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
    # Normalise integer-valued reals such as "1.0" or "2.147483648E9" only when exact.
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
            raise DQError(f"non-printable byte in header card at offset {pos - CARD}")
        text = card.decode("ascii")
        if text.rstrip() == "END":
            length = (pos - offset + BLOCK - 1) // BLOCK * BLOCK
            if offset + length > limit:
                raise DQError("header padding runs past the fetched bytes")
            if bytes(buf[pos:offset + length]).strip(b" "):
                raise DQError("non-blank bytes after END card")
            return cards, length
        if text[8:10] != "= ":
            continue
        key = text[:8].rstrip()
        if _KEY_RE.match(key):
            cards.setdefault(key, _card_value(text))
    raise DQError(f"no END card within the fetched bytes for header at offset {offset}")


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
            raise DQError(f"{what} {key}={cards.get(key)!r}, required {want!r}")


def check_primary(primary: dict, filename: str | None = None) -> None:
    _require(primary, PRIMARY_REQUIRED, "primary")
    if primary.get("DETECTOR") not in SW_DETECTORS:
        raise DQError(f"DETECTOR {primary.get('DETECTOR')!r} is not a NIRCam SW detector")
    if primary.get("PUPIL") not in SW_PUPILS:
        raise DQError(f"PUPIL {primary.get('PUPIL')!r} is not a direct-imaging SW pupil element")
    if primary.get("CORONMSK", "NONE") not in ("NONE", ""):
        raise DQError(f"CORONMSK {primary.get('CORONMSK')!r}")
    if filename is not None and primary.get("FILENAME") != filename:
        raise DQError(f"FILENAME {primary.get('FILENAME')!r} != {filename!r}")
    det = primary["DETECTOR"].lower()
    if filename is not None and not filename.endswith(f"_{det}_rate.fits"):
        raise DQError(f"file name {filename!r} does not match DETECTOR {det}")


def check_image(cards: dict, required: dict, what: str) -> None:
    _require(cards, IMAGE_REQUIRED, what)
    _require(cards, required, what)
    if "BLANK" in cards:
        raise DQError(f"{what} declares BLANK")


class Pieces:
    """Sparse view of a remote file: {offset: bytes}."""

    def __init__(self, pieces: dict[int, bytes]):
        self.pieces = dict(sorted(pieces.items()))

    def view(self, offset: int) -> memoryview:
        for start, data in self.pieces.items():
            if start <= offset < start + len(data):
                return memoryview(data)[offset - start:]
        raise DQError(f"no fetched piece covers offset {offset}")


def walk(pieces: Pieces, filename: str | None = None) -> dict:
    """Walk PRIMARY, SCI, ERR, DQ headers; return the layout with every offset."""
    primary, plen = parse_header(pieces.view(0), 0)
    check_primary(primary, filename)
    layout = {"primary": primary, "primary_len": plen}
    offset = plen
    for name, required in (("SCI", SCI_REQUIRED), ("ERR", ERR_REQUIRED), ("DQ", DQ_REQUIRED)):
        cards, hlen = parse_header(pieces.view(offset), 0)
        check_image(cards, required, name)
        dlen = data_length(cards)
        layout[name.lower()] = {"header_offset": offset, "header_len": hlen,
                                "data_offset": offset + hlen, "data_len": dlen, "cards": cards}
        offset += hlen + padded(dlen)
    if layout["dq"]["data_len"] != DQ_BYTES:
        raise DQError(f"DQ data length {layout['dq']['data_len']} != {DQ_BYTES}")
    return layout


def decode_dq_le(raw: bytes) -> bytes:
    """Big-endian int32 + BZERO 2**31 -> little-endian uint32 (XOR of the sign bit, byte reverse)."""
    if len(raw) % 4:
        raise DQError("DQ data length is not a multiple of 4")
    out = bytearray(len(raw))
    out[0::4] = raw[3::4]
    out[1::4] = raw[2::4]
    out[2::4] = raw[1::4]
    out[3::4] = raw[0::4].translate(_XOR80)
    return bytes(out)


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))
