"""Minimal pure-stdlib reader for Chandra Level-1 aspect solution files.

Used by discover.py, download_check.py and build.py (verify.sh carries its own
independent reader). Handles multi-block FITS headers (2880-byte blocks) and
trailing data padding.
"""
from __future__ import annotations

import gzip
import struct
import zlib

BLOCK = 2880
ROW_BYTES = 124

# Expected ASPSOL column layout: (TTYPE, TFORM, byte offset within the row).
LAYOUT = [
    ("time", "1D", 0),
    ("ra_err", "1E", 8),
    ("dec_err", "1E", 12),
    ("roll_err", "1E", 16),
    ("dy_err", "1E", 20),
    ("dz_err", "1E", 24),
    ("dtheta_err", "1E", 28),
    ("roll_bias", "1E", 32),
    ("pitch_bias", "1E", 36),
    ("yaw_bias", "1E", 40),
    ("roll_bias_err", "1E", 44),
    ("pitch_bias_err", "1E", 48),
    ("yaw_bias_err", "1E", 52),
    ("ra", "1D", 56),
    ("dec", "1D", 64),
    ("roll", "1D", 72),
    ("dy", "1E", 80),
    ("dz", "1E", 84),
    ("dtheta", "1E", 88),
    ("q_att", "4D", 92),
]

# SIM translation-table Z position (mm) that puts ACIS-S at the focus
# (about -190 mm; ACIS-I is about -233, HRC-I +126, HRC-S +250).
SIM_Z_ACIS_S = (-200.0, -180.0)


class FitsError(ValueError):
    pass


def _value(card: str) -> str:
    raw = card[10:]
    raw = raw.strip()
    if raw.startswith("'"):
        end = 1
        out = []
        while end < len(raw):
            ch = raw[end]
            if ch == "'":
                if end + 1 < len(raw) and raw[end + 1] == "'":
                    out.append("'")
                    end += 2
                    continue
                break
            out.append(ch)
            end += 1
        return "".join(out).rstrip()
    return raw.split("/")[0].strip()


def parse_header(buf: bytes, offset: int) -> tuple[dict[str, str], int]:
    """Parse one FITS header starting at offset. Returns (cards, data_offset).

    Raises FitsError('incomplete') if buf ends before END.
    """
    cards: dict[str, str] = {}
    pos = offset
    while True:
        if pos + BLOCK > len(buf):
            raise FitsError("incomplete header")
        block = buf[pos : pos + BLOCK]
        pos += BLOCK
        for j in range(0, BLOCK, 80):
            card = block[j : j + 80].decode("ascii", "strict")
            key = card[:8].strip()
            if key == "END":
                return cards, pos
            if card[8:10] == "= " and key not in cards:
                cards[key] = _value(card)


def data_unit_span(cards: dict[str, str]) -> tuple[int, int]:
    """(data bytes, padded bytes) for a header with NAXIS=2, PCOUNT=0."""
    naxis = int(cards.get("NAXIS", "0"))
    if naxis == 0:
        return 0, 0
    size = abs(int(cards["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        size *= int(cards[f"NAXIS{i}"])
    size += int(cards.get("PCOUNT", "0"))
    padded = (size + BLOCK - 1) // BLOCK * BLOCK
    return size, padded


def check_aspsol_header(cards: dict[str, str]) -> list[str]:
    """Return a list of layout problems (empty when the layout is as expected)."""
    problems = []
    want = {
        "XTENSION": "BINTABLE",
        "EXTNAME": "ASPSOL",
        "BITPIX": "8",
        "NAXIS": "2",
        "NAXIS1": str(ROW_BYTES),
        "PCOUNT": "0",
        "GCOUNT": "1",
        "TFIELDS": str(len(LAYOUT)),
        "INSTRUME": "PCAD",
        "TELESCOP": "CHANDRA",
        "HDUCLAS2": "ASPSOL",
    }
    for key, value in want.items():
        if cards.get(key) != value:
            problems.append(f"{key}={cards.get(key)!r} (want {value!r})")
    for i, (name, form, _off) in enumerate(LAYOUT, start=1):
        if cards.get(f"TTYPE{i}") != name or cards.get(f"TFORM{i}") != form:
            problems.append(
                f"column {i} is {cards.get(f'TTYPE{i}')!r}/{cards.get(f'TFORM{i}')!r}, want {name!r}/{form!r}"
            )
    for i in range(14, 17):
        if cards.get(f"TUNIT{i}") != "deg":
            problems.append(f"TUNIT{i}={cards.get(f'TUNIT{i}')!r} (want 'deg')")
    try:
        if abs(float(cards.get("DTASPSOL", "nan")) - 0.25625) > 1e-9:
            problems.append(f"DTASPSOL={cards.get('DTASPSOL')}")
    except ValueError:
        problems.append("DTASPSOL unparsable")
    return problems


def regime_problems(cards: dict[str, str], obsid: int) -> list[str]:
    """Selection checks: ACIS-S imaging, standard pointing, non-zero dither."""
    problems = []
    if cards.get("OBS_ID", "").strip() != str(obsid):
        problems.append(f"OBS_ID={cards.get('OBS_ID')!r}")
    if cards.get("GRATING") != "NONE":
        problems.append(f"GRATING={cards.get('GRATING')!r}")
    if cards.get("OBS_MODE") != "POINTING":
        problems.append(f"OBS_MODE={cards.get('OBS_MODE')!r}")
    if cards.get("DATACLAS") != "OBSERVED":
        problems.append(f"DATACLAS={cards.get('DATACLAS')!r}")
    try:
        sim_z = float(cards["SIM_Z"])
        if not SIM_Z_ACIS_S[0] <= sim_z <= SIM_Z_ACIS_S[1]:
            problems.append(f"SIM_Z={sim_z} not ACIS-S")
    except (KeyError, ValueError):
        problems.append("SIM_Z missing")
    for key in ("PITCHAMP", "YAWAMP"):
        try:
            amp = float(cards[key])
            if not amp > 1e-3:  # degrees; zero/absent dither excluded
                problems.append(f"{key}={amp} (dither off)")
        except (KeyError, ValueError):
            problems.append(f"{key} missing")
    return problems


def fits_datasum(data: bytes) -> int:
    """FITS ones'-complement 32-bit checksum of a padded data unit."""
    if len(data) % 4:
        raise FitsError("data unit not a multiple of 4 bytes")
    total = 0
    step = 1 << 20  # 1 MiB chunks keep memory bounded
    for start in range(0, len(data), step):
        chunk = data[start : start + step]
        total += sum(struct.unpack(f">{len(chunk) // 4}I", chunk))
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


def decompress_prefix(gz_prefix: bytes) -> bytes:
    """Decompress as much of a truncated gzip stream as possible."""
    return zlib.decompressobj(31).decompress(gz_prefix)


def read_fits_gz(path) -> bytes:
    with gzip.open(path, "rb") as handle:
        return handle.read()


def open_asol(raw: bytes):
    """Parse primary + ASPSOL headers; return (primary, aspsol, data_off, nrows)."""
    primary, off = parse_header(raw, 0)
    if primary.get("SIMPLE") != "T":
        raise FitsError("not a FITS file")
    _n, padded = data_unit_span(primary)
    off += padded
    aspsol, data_off = parse_header(raw, off)
    nrows = int(aspsol["NAXIS2"])
    return primary, aspsol, data_off, nrows
