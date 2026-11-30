#!/usr/bin/env python3
"""Pure-stdlib reader for FUSE raw time-tag (TTAG) photon files, segment 1A.

File layout (FUSE Data Handbook, "The Science Data Files", Table 4.6):
  HDU 1  empty primary header (NAXIS = 0) with all observation keywords
  HDU 2  BINTABLE photon event list: TIME 1E, X 1I, Y 1I, PHA 1B (9-byte rows)
  HDU 3  BINTABLE good-time intervals

Only the PHA column (byte 8 of each 9-byte row, unsigned, 0-31) is emitted.
"""
from __future__ import annotations

import gzip
import struct
import zlib

BLOCK = 2880
CARD = 80

PRIMARY_REQUIREMENTS = {
    "SIMPLE": "T",
    "NAXIS": "0",
    "EXTEND": "T",
    "TELESCOP": "FUSE",
    "INSTRUME": "FUV",
    "FILETYPE": "RAW PHOTON ADDRESS",
    "INSTMODE": "TTAG",
    "DETECTOR": "1A",
}
EVENTS_REQUIREMENTS = {
    "XTENSION": "BINTABLE",
    "EXTNAME": "EVENTS",
    "BITPIX": "8",
    "NAXIS": "2",
    "NAXIS1": "9",
    "PCOUNT": "0",
    "GCOUNT": "1",
    "TFIELDS": "4",
    "TTYPE1": "TIME",
    "TFORM1": "1E",
    "TTYPE2": "X",
    "TFORM2": "1I",
    "TTYPE3": "Y",
    "TFORM3": "1I",
    "TTYPE4": "PHA",
    "TFORM4": "1B",
}
# Scale/zero keywords that would change the meaning of the stored PHA byte.
FORBIDDEN_EVENTS_KEYS = ("TSCAL4", "TZERO4", "TNULL4", "THEAP")
PHA_MAX = 31
# Detector-1 MCP-A (segment 1A) HV bias settings over the exposure: both the
# minimum (DET1HVAL) and maximum (DET1HVAH) must lie in the operating range.
# Science settings in 1999-2007 are 127-164; 70 is the reduced (SAA / safe)
# level and 0-1 is off. Values above 255 are corrupt header entries.
MIN_DET1_HV = 100
MAX_DET1_HV = 255
# Degeneracy backstop per exposure. Electronic stim pulses (about 1e4 events per
# exposure at PHA 15/16, at fixed X near 0 and 16383) dominate short exposures
# of faint targets: the highest mode share at operating HV is 0.88
# (i90409010011, 130 s). Exposures with the HV reduced reach 0.997.
MAX_MODE_FRACTION = 0.95
MIN_DISTINCT = 20


class TtagError(ValueError):
    pass


def _value(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end >= 0 and raw[end + 1:end + 2] == "'":
            end = raw.find("'", end + 2)
        if end < 0:
            raise TtagError(f"unterminated string value: {raw!r}")
        return raw[1:end].replace("''", "'").strip()
    return raw.split("/", 1)[0].strip()


def parse_header(buf: bytes, offset: int) -> tuple[dict[str, str], int]:
    """Parse one FITS header starting at offset; return (cards, data_offset)."""
    cards: dict[str, str] = {}
    pos = offset
    while True:
        if pos + BLOCK > len(buf):
            raise TtagError(f"header at {offset} truncated before END card")
        block = buf[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, CARD):
            card = block[i:i + CARD].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                return cards, pos
            if card[8:10] == "= " and key and key not in cards:
                cards[key] = _value(card[10:])


def check_requirements(cards: dict[str, str], req: dict[str, str], what: str) -> None:
    for key, want in req.items():
        got = cards.get(key)
        if got is None:
            raise TtagError(f"{what}: missing {key}")
        if got.upper() != want:
            raise TtagError(f"{what}: {key}={got!r}, expected {want!r}")


def int_card(cards: dict[str, str], key: str) -> int:
    try:
        return int(cards[key])
    except (KeyError, ValueError) as exc:
        raise TtagError(f"bad integer card {key}={cards.get(key)!r}") from exc


def parse_headers(buf: bytes) -> tuple[dict[str, str], dict[str, str], int]:
    """Validate primary + EVENTS headers; return (primary, events, events_data_offset).

    Works on a prefix of the decompressed file (range probe) or the full file.
    """
    prim, off = parse_header(buf, 0)
    check_requirements(prim, PRIMARY_REQUIREMENTS, "primary")
    if int_card(prim, "EXP_STAT") != 0:
        raise TtagError(f"primary: EXP_STAT={prim.get('EXP_STAT')} (not good)")
    # Segment 1A must be at operating high voltage for the whole exposure.
    # DET1HVAL / DET1HVAH are the minimum / maximum detector-1 MCP-A HV bias
    # settings during the exposure. At the reduced level (70) or off (0-1)
    # the detector records almost only electronic stim pulses, which sit at
    # PHA 15/16 regardless of HV (e.g. p10164050011, DET1HVAL=DET1HVAH=70:
    # 99.7% of PHA = 15); exposures ramped from 70 to full HV mix both regimes.
    hv_lo, hv_hi = int_card(prim, "DET1HVAL"), int_card(prim, "DET1HVAH")
    if not (MIN_DET1_HV <= hv_lo <= hv_hi <= MAX_DET1_HV):
        raise TtagError(f"primary: DET1HVAL={hv_lo} DET1HVAH={hv_hi} outside "
                        f"{MIN_DET1_HV}-{MAX_DET1_HV} (segment 1A not at operating HV throughout)")
    ev, data_off = parse_header(buf, off)
    check_requirements(ev, EVENTS_REQUIREMENTS, "events")
    for key in FORBIDDEN_EVENTS_KEYS:
        if key in ev:
            raise TtagError(f"events: unexpected {key}")
    nrows = int_card(ev, "NAXIS2")
    if nrows != int_card(prim, "NEVENTS"):
        raise TtagError(f"events: NAXIS2={nrows} != NEVENTS={prim.get('NEVENTS')}")
    return prim, ev, data_off


def gunzip_checked(data: bytes, crc32_hex: str | None = None, isize: int | None = None) -> bytes:
    """Decompress a single-member gzip file, checking the pinned trailer."""
    if len(data) < 18 or data[:2] != b"\x1f\x8b":
        raise TtagError("not a gzip stream")
    crc, size = struct.unpack("<II", data[-8:])
    if crc32_hex is not None and f"{crc:08x}" != crc32_hex.lower():
        raise TtagError(f"gzip CRC32 {crc:08x} != pinned {crc32_hex}")
    if isize is not None and size != isize:
        raise TtagError(f"gzip ISIZE {size} != pinned {isize}")
    raw = gzip.decompress(data)  # verifies member CRC32/ISIZE itself
    if len(raw) % (2 ** 32) != size or zlib.crc32(raw) != crc:
        raise TtagError("gzip trailer does not match decompressed payload")
    return raw


def decode(raw: bytes) -> tuple[bytes, dict[str, str], dict[str, str]]:
    """Return (pha_bytes, primary_cards, events_cards) from a full decompressed file."""
    if len(raw) % BLOCK:
        raise TtagError(f"decompressed size {len(raw)} is not a multiple of {BLOCK}")
    prim, ev, data_off = parse_headers(raw)
    nrows = int_card(ev, "NAXIS2")
    nbytes = 9 * nrows
    end = data_off + nbytes
    padded = data_off + -(-nbytes // BLOCK) * BLOCK
    if padded > len(raw):
        raise TtagError("events data unit truncated")
    if any(raw[end:padded]):
        raise TtagError("nonzero FITS padding after events table")
    pha = raw[data_off + 8:end:9]
    if len(pha) != nrows:
        raise TtagError("PHA extraction length mismatch")
    if nrows and max(pha) > PHA_MAX:
        raise TtagError(f"PHA value {max(pha)} outside 0-{PHA_MAX}")
    # The third HDU (good-time intervals) must follow; check it is a BINTABLE.
    if padded + BLOCK <= len(raw):
        gti, _ = parse_header(raw, padded)
        if gti.get("XTENSION", "").upper() != "BINTABLE":
            raise TtagError("HDU 3 is not a BINTABLE")
    else:
        raise TtagError("missing good-time-interval extension")
    return pha, prim, ev


def probe_prefix(gz_prefix: bytes) -> bytes:
    """Decompress as much as possible of a truncated gzip prefix."""
    d = zlib.decompressobj(31)
    return d.decompress(gz_prefix)
