#!/usr/bin/env python3
"""FITS reader and regime check for raw HARPS HAM tungsten flat frames (used by discover, download, build).

A raw HARPS file (HARPS.<DATE-OBS>.fits after .Z decompression) is:
  primary HDU: header only (NAXIS = 0), ~54-61 KB of cards
  extension 1: XTENSION IMAGE, BITPIX 16, 2148 x 4096, BZERO 32768 (detector chip index 1)
  extension 2: XTENSION IMAGE, BITPIX 16, 2148 x 4096, BZERO 32768 (detector chip index 2)
and nothing else. Every image row is 50 prescan + 2048 active + 50 overscan columns.

Commands:
  harps_fits.py check-prefix <fits_prefix>   # discovery: primary + first extension header only
  harps_fits.py check-stream                 # download: full decompressed FITS on stdin
"""
from __future__ import annotations

import hashlib
import sys

BLOCK = 2880
CARD = 80
NAXIS1 = 2148
NAXIS2 = 4096
CHIP_BYTES = NAXIS1 * NAXIS2 * 2
CHIP_PADDED = (CHIP_BYTES + BLOCK - 1) // BLOCK * BLOCK
EXPTIME_MIN = 24.99
EXPTIME_MAX = 25.0

PRIMARY_EXPECT = {
    "SIMPLE": "T",
    "BITPIX": "16",
    "NAXIS": "0",
    "INSTRUME": "HARPS",
    "TELESCOP": "ESO-3P6",
    "ESO DPR CATG": "CALIB",
    "ESO DPR TECH": "ECHELLE",
    "ESO DPR TYPE": "LAMP,LAMP,TUN",
    "ESO TPL ID": "HARPS_ech_cal_tunAB",
    "ESO INS MODE": "HARPS",
    "ESO DET CHIPS": "2",
    "ESO DET OUTPUTS": "2",
    "ESO DET READ SPEED": "416kHz,1,high",
    "ESO DET READ MODE": "normal",
    "ESO DET READ CLOCK": "416kpx/rr",
    "ESO DET WIN1 BINX": "1",
    "ESO DET WIN1 BINY": "1",
    "ESO DET WIN1 NX": "4296",
    "ESO DET WIN1 NY": "4096",
    "ESO DET WIN1 NDIT": "1",
    "ESO DET EXP TYPE": "Normal",
    "ESO INS LAMP6 NAME": "HALO",
    "ESO INS LAMP6 ST": "T",
}

EXT_EXPECT = {
    "XTENSION": "IMAGE",
    "BITPIX": "16",
    "NAXIS": "2",
    "NAXIS1": str(NAXIS1),
    "NAXIS2": str(NAXIS2),
    "EXTNAME": "CCD-44",
    "ESO DET OUT1 PRSCX": "50",
    "ESO DET OUT1 OVSCX": "50",
    "ESO DET OUT1 PRSCY": "0",
    "ESO DET OUT1 OVSCY": "0",
    "ESO DET OUT1 NX": "2048",
    "ESO DET OUT1 NY": "4096",
}


class RegimeError(ValueError):
    pass


def _value(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1 : end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].rstrip() if end != -1 else raw[1:].rstrip()
    return raw.split("/", 1)[0].strip()


def parse_header(blob: bytes, offset: int) -> tuple[dict[str, str], int]:
    """Parse one FITS header starting at offset; return (cards, offset just after the header)."""
    cards: dict[str, str] = {}
    pos = offset
    while True:
        block = blob[pos : pos + BLOCK]
        if len(block) < BLOCK:
            raise RegimeError(f"truncated header at byte {pos}")
        pos += BLOCK
        for i in range(0, BLOCK, CARD):
            card = block[i : i + CARD].decode("ascii", errors="strict")
            key = card[:8].rstrip()
            if key == "END":
                return cards, pos
            if card.startswith("HIERARCH "):
                name, sep, rest = card[9:].partition("=")
                if sep:
                    cards[" ".join(name.split())] = _value(rest)
            elif card[8:10] == "= ":
                cards[key] = _value(card[10:])


def _float(cards: dict[str, str], key: str) -> float:
    try:
        return float(cards[key])
    except (KeyError, ValueError) as exc:
        raise RegimeError(f"missing or bad {key}") from exc


def check_primary(cards: dict[str, str]) -> dict:
    bad = [f"{k}={cards.get(k)!r} (want {v!r})" for k, v in PRIMARY_EXPECT.items() if cards.get(k) != v]
    exptime = _float(cards, "EXPTIME")
    if not EXPTIME_MIN <= exptime <= EXPTIME_MAX:
        bad.append(f"EXPTIME {exptime} outside {EXPTIME_MIN}..{EXPTIME_MAX}")
    if bad:
        raise RegimeError("primary header off-regime: " + "; ".join(bad))
    return {
        "date_obs": cards.get("DATE-OBS", ""),
        "exptime": exptime,
        "prog_id": cards.get("ESO OBS PROG ID", ""),
        "arcfile": cards.get("ARCFILE", ""),
    }


def check_extension(cards: dict[str, str], index: int) -> dict:
    bad = [f"{k}={cards.get(k)!r} (want {v!r})" for k, v in EXT_EXPECT.items() if cards.get(k) != v]
    if _float(cards, "BZERO") != 32768.0:
        bad.append(f"BZERO {cards.get('BZERO')}")
    if _float(cards, "BSCALE") != 1.0:
        bad.append(f"BSCALE {cards.get('BSCALE')}")
    if cards.get(f"ESO DET CHIP{index} INDEX") != str(index):
        bad.append(f"ESO DET CHIP{index} INDEX={cards.get(f'ESO DET CHIP{index} INDEX')!r} (want {index})")
    if cards.get("ESO DET OUT1 CHIP", str(index)) != str(index):
        bad.append(f"ESO DET OUT1 CHIP={cards.get('ESO DET OUT1 CHIP')!r} (want {index})")
    if "PCOUNT" in cards and cards["PCOUNT"] != "0" or "GCOUNT" in cards and cards["GCOUNT"] != "1":
        bad.append("PCOUNT/GCOUNT not 0/1")
    if bad:
        raise RegimeError(f"extension {index} header off-regime: " + "; ".join(bad))
    return {"gain": _float(cards, "ESO DET OUT1 GAIN"), "ron": _float(cards, "ESO DET OUT1 RON")}


def layout(blob: bytes) -> dict:
    """Validate a complete decompressed file; return offsets of both chip arrays and facts."""
    cards0, pos = parse_header(blob, 0)
    facts = check_primary(cards0)
    facts["primary_header_bytes"] = pos
    facts["primary_header_sha256"] = hashlib.sha256(blob[:pos]).hexdigest()
    chips = []
    for index in (1, 2):
        cards, data_off = parse_header(blob, pos)
        chip = check_extension(cards, index)
        chip["header_bytes"] = data_off - pos
        chip["data_offset"] = data_off
        end = data_off + CHIP_BYTES
        if len(blob) < data_off + CHIP_PADDED:
            raise RegimeError(f"extension {index} data truncated")
        if any(blob[end : data_off + CHIP_PADDED]):
            raise RegimeError(f"extension {index} data padding is not zero")
        chips.append(chip)
        pos = data_off + CHIP_PADDED
    if pos != len(blob):
        raise RegimeError(f"{len(blob) - pos} unexpected bytes after the second extension (want exactly 3 HDUs)")
    facts["chips"] = chips
    return facts


def check_prefix(blob: bytes) -> dict:
    cards0, pos = parse_header(blob, 0)
    facts = check_primary(cards0)
    facts["primary_header_bytes"] = pos
    facts["primary_header_sha256"] = hashlib.sha256(blob[:pos]).hexdigest()
    cards1, _ = parse_header(blob, pos)
    check_extension(cards1, 1)
    return facts


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "check-prefix":
        with open(argv[2], "rb") as handle:
            facts = check_prefix(handle.read())
        print(f"date_obs={facts['date_obs']}\texptime={facts['exptime']}\tprimary_header_bytes={facts['primary_header_bytes']}"
              f"\tprimary_header_sha256={facts['primary_header_sha256']}\tprog_id={facts['prog_id']}")
        return 0
    if len(argv) == 2 and argv[1] == "check-stream":
        blob = sys.stdin.buffer.read()
        facts = layout(blob)
        print(f"date_obs={facts['date_obs']} exptime={facts['exptime']} fits_bytes={len(blob)} "
              f"primary_header_sha256={facts['primary_header_sha256']} fits_sha256={hashlib.sha256(blob).hexdigest()}")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv))
    except RegimeError as exc:
        print(f"REGIME_ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
