#!/usr/bin/env python3
"""Shared helpers for the HST WFC3/UVIS FLT DQ recipe (discover, download check, build).

Pure standard library. verify.py deliberately does NOT import this module.

- FITS header parsing over sparse byte pieces fetched with HTTP Range requests
- HDU walk PRIMARY -> (SCI, ERR, DQ) x 2 chips, offsets computed from the cards (never hard-coded)
- regime assertions on the primary and extension headers
- DQ decode: big-endian int16 (no BZERO/BSCALE) -> little-endian uint16, 0 <= v < 32768
"""
from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

DATASET_ID = "mast_hst_wfc3_uvis_flt_dq_bitfield_u16"
SERIES_ID = "wfc3_uvis_flt_chip_dq_bitfield_u16"
BLOCK = 2880
CARD = 80
NAXIS1 = 4096
NAXIS2 = 2051
DQ_VALUES = NAXIS1 * NAXIS2
DQ_BYTES = DQ_VALUES * 2
FILTERS = ("F606W", "F814W")
EXPTIME_MIN = 340.0
EXPTIME_MAX = 720.0
# Full-frame UVIS apertures (target placement only; readout is the whole 2 x 4096 x 2051 frame).
APERTURE_RE = re.compile(r"^UVIS(-CENTER|-FIX|1|2|1-FIX|2-FIX|-IR-FIX)?$")
CR_DRIZZLE_BIT = 4096   # cosmic ray flagged by AstroDrizzle (pipeline CR rejection of the dither set)
CR_WF3REJ_BIT = 8192    # cosmic ray flagged by calwf3 wf3rej (CR-SPLIT/REPEAT combination): must be absent
MIN_DISTINCT = 6

PRIMARY_REQUIRED = {
    "SIMPLE": "T",
    "NAXIS": "0",
    "INSTRUME": "WFC3",
    "DETECTOR": "UVIS",
    "SUBARRAY": "F",
    "OBSTYPE": "IMAGING",
    "OBSMODE": "ACCUM",
    "IMAGETYP": "EXT",
    "EXPFLAG": "NORMAL",
    "ASN_MTYP": "EXP-DTH",
    "CRCORR": "OMIT",
}
IMAGE_REQUIRED = {"XTENSION": "IMAGE", "NAXIS": "2", "NAXIS1": str(NAXIS1), "NAXIS2": str(NAXIS2),
                  "PCOUNT": "0", "GCOUNT": "1"}
EXT_REQUIRED = {"SCI": {"EXTNAME": "SCI", "BITPIX": "-32"},
                "ERR": {"EXTNAME": "ERR", "BITPIX": "-32"},
                "DQ": {"EXTNAME": "DQ", "BITPIX": "16"}}
# HDU order of a calwf3 UVIS FLT: EXTVER 1 = CCDCHIP 2 (EXT 1-3), EXTVER 2 = CCDCHIP 1 (EXT 4-6).
CHIPS = ((1, 2), (2, 1))   # (EXTVER, CCDCHIP)

_KEY_RE = re.compile(r"^[A-Z0-9_-]{1,8}$")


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
    if primary.get("FILTER") not in FILTERS:
        raise DQError(f"FILTER {primary.get('FILTER')!r} not in {FILTERS}")
    if not APERTURE_RE.match(primary.get("APERTURE", "")):
        raise DQError(f"APERTURE {primary.get('APERTURE')!r} is not a full-frame UVIS aperture")
    exptime = float(primary.get("EXPTIME", "nan"))
    if not EXPTIME_MIN <= exptime <= EXPTIME_MAX:
        raise DQError(f"EXPTIME {exptime} outside [{EXPTIME_MIN}, {EXPTIME_MAX}]")
    if filename is not None and primary.get("FILENAME") != filename:
        raise DQError(f"FILENAME {primary.get('FILENAME')!r} != {filename!r}")


def check_image(cards: dict, name: str, extver: int, chip: int) -> None:
    what = f"{name} EXTVER {extver}"
    _require(cards, IMAGE_REQUIRED, what)
    _require(cards, EXT_REQUIRED[name], what)
    if cards.get("EXTVER") != str(extver):
        raise DQError(f"{what}: EXTVER={cards.get('EXTVER')!r}")
    if "CCDCHIP" in cards and cards["CCDCHIP"] != str(chip):
        raise DQError(f"{what}: CCDCHIP={cards.get('CCDCHIP')!r}, expected {chip}")
    if name == "SCI" and cards.get("CCDCHIP") != str(chip):
        raise DQError(f"{what}: SCI CCDCHIP={cards.get('CCDCHIP')!r}, expected {chip}")
    if name == "DQ":
        for key in ("BZERO", "BSCALE", "BLANK"):
            if key in cards:
                raise DQError(f"{what}: DQ declares {key}={cards[key]!r}")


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
    """Walk PRIMARY and the six image HDUs; return the layout with every offset.

    layout["hdus"] = list of 6 dicts (name, extver, chip, header_offset, header_len,
    data_offset, data_len, cards) in file order.
    """
    primary, plen = parse_header(pieces.view(0), 0)
    check_primary(primary, filename)
    layout = {"primary": primary, "primary_len": plen, "hdus": []}
    offset = plen
    for extver, chip in CHIPS:
        for name in ("SCI", "ERR", "DQ"):
            cards, hlen = parse_header(pieces.view(offset), 0)
            check_image(cards, name, extver, chip)
            dlen = data_length(cards)
            layout["hdus"].append({"name": name, "extver": extver, "chip": chip,
                                   "header_offset": offset, "header_len": hlen,
                                   "data_offset": offset + hlen, "data_len": dlen, "cards": cards})
            offset += hlen + padded(dlen)
    for h in layout["hdus"]:
        if h["name"] == "DQ" and h["data_len"] != DQ_BYTES:
            raise DQError(f"DQ data length {h['data_len']} != {DQ_BYTES}")
    layout["image_end"] = offset
    return layout


def layout_columns(layout: dict) -> dict[str, str]:
    """Flatten the byte layout into the sources.tsv columns."""
    h = layout["hdus"]
    return {
        "sci1_data_offset": str(h[0]["data_offset"]),
        "err1_header_offset": str(h[1]["header_offset"]), "err1_header_len": str(h[1]["header_len"]),
        "dq1_header_offset": str(h[2]["header_offset"]), "dq1_data_offset": str(h[2]["data_offset"]),
        "sci2_header_offset": str(h[3]["header_offset"]), "sci2_header_len": str(h[3]["header_len"]),
        "err2_header_offset": str(h[4]["header_offset"]), "err2_header_len": str(h[4]["header_len"]),
        "dq2_header_offset": str(h[5]["header_offset"]), "dq2_data_offset": str(h[5]["data_offset"]),
    }


LAYOUT_KEYS = ("sci1_data_offset", "err1_header_offset", "err1_header_len", "dq1_header_offset",
               "dq1_data_offset", "sci2_header_offset", "sci2_header_len", "err2_header_offset",
               "err2_header_len", "dq2_header_offset", "dq2_data_offset")


def piece_plan(src: dict) -> list[tuple[str, int, int]]:
    """(piece name, start offset, length) of the six byte ranges fetched per file."""
    g = {k: int(src[k]) for k in LAYOUT_KEYS}
    return [
        ("a", 0, g["sci1_data_offset"]),
        ("b", g["err1_header_offset"], g["err1_header_len"]),
        ("dq1", g["dq1_header_offset"], g["dq1_data_offset"] - g["dq1_header_offset"] + DQ_BYTES),
        ("d", g["sci2_header_offset"], g["sci2_header_len"]),
        ("e", g["err2_header_offset"], g["err2_header_len"]),
        ("dq2", g["dq2_header_offset"], g["dq2_data_offset"] - g["dq2_header_offset"] + DQ_BYTES),
    ]


def decode_dq_le(raw: bytes) -> bytes:
    """Big-endian int16 -> little-endian uint16 (byte swap); rejects negative words (bit 15 set)."""
    if len(raw) % 2:
        raise DQError("DQ data length is not a multiple of 2")
    if any(b & 0x80 for b in raw[0::2]):
        raise DQError("negative DQ word (bit 15 set)")
    out = bytearray(len(raw))
    out[0::2] = raw[1::2]
    out[1::2] = raw[0::2]
    return bytes(out)


def dq_stats(words) -> dict:
    """Value statistics of one decoded chip (array('H') or list of ints)."""
    counts = Counter(words)
    n = len(words)
    bits = {1 << b: sum(c for v, c in counts.items() if v & (1 << b)) for b in range(16)}
    return {"n": n, "zero_count": counts.get(0, 0), "minimum": min(counts), "maximum": max(counts),
            "distinct": len(counts), "bit_counts": bits,
            "top_codes": sorted(counts.items(), key=lambda kv: -kv[1])[:8]}


def dq_semantics(stats: dict) -> None:
    """Content rules shared by download, build (verify re-implements them)."""
    if stats["n"] != DQ_VALUES:
        raise DQError(f"{stats['n']} DQ values, expected {DQ_VALUES}")
    if stats["minimum"] == stats["maximum"]:
        raise DQError("constant DQ image")
    if stats["maximum"] >= 32768:
        raise DQError("DQ word >= 32768")
    if stats["distinct"] < MIN_DISTINCT:
        raise DQError(f"only {stats['distinct']} distinct DQ words (< {MIN_DISTINCT})")
    if stats["bit_counts"][CR_WF3REJ_BIT]:
        raise DQError(f"{stats['bit_counts'][CR_WF3REJ_BIT]} pixels carry the wf3rej CR bit 8192")
    if not stats["bit_counts"][CR_DRIZZLE_BIT]:
        raise DQError("no AstroDrizzle CR flag (bit 4096): CR-flag state differs from the recipe regime")


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))
