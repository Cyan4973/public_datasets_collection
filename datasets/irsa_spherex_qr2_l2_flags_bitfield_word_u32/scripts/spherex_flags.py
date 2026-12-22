#!/usr/bin/env python3
"""Minimal FITS reader for the FLAGS extension of SPHEREx QR2 Level-2 spectral images.

Used by discover.py, check_payload.py and build.py. verify.py deliberately carries its own,
separately written card parser, decoder and statistics so that the two paths cross-check.
Pure standard library; no network I/O.

Two local byte ranges exist per pinned file:
  headers  = bytes [0, image_data_offset): PRIMARY header + IMAGE header (IMAGE data skipped)
  flags    = bytes [flags_hdr_offset, flags_hdr_offset + flags_hdr_len + 16,646,400):
             the complete FLAGS extension HDU (header + data unit; 16,646,400 is an exact
             multiple of 2,880, so there is no padding)
with flags_hdr_offset = image_data_offset + 16,646,400 (the IMAGE data unit).
"""
from __future__ import annotations

import array
import collections
import hashlib
import math
import re
import sys

BLOCK = 2880
CARD = 80
NAXIS1 = 2040
NAXIS2 = 2040
VALUES = NAXIS1 * NAXIS2  # 4,161,600
DATA_BYTES = VALUES * 4  # 16,646,400 (exactly 5,780 FITS blocks)
MAX_HEADER_BLOCKS = 64
WORD_LIMIT = 1 << 22  # bits 0..21 are the defined range (MP_SOURCE = 21 is the highest)
MODAL_SHARE_MAX = 0.80  # content rule: a file whose most common word covers >= 80% is skipped
MIN_DISTINCT_WORDS = 8
PIPELINE_VERSION = "6.4+psffix1"

NAME_RE = re.compile(
    r"^level2_(?P<group>2025W\d\d_\d[A-Z])_(?P<obs>\d{4})_(?P<exp>\d)D(?P<det>\d)_spx_(?P<ver>l2b-v20-2025-\d{3})\.fits$"
)

# The bit-definition block of the QR2 l2b-v20 FLAGS header, byte-for-byte (80-char cards, in
# order). Every pinned file must carry exactly these cards.
MASK_CARDS = (
    "BUNIT   = '' / Unit of flag pixel value (dimensionless)",
    "EXTTYPE = 'MASK    '           / Extension can be used as a mask overlay",
    "HIERARCH MP_TRANSIENT = 0 / Transient detected during SUR",
    "HIERARCH MP_OVERFLOW = 1 / Overflow detected during SUR",
    "HIERARCH MP_SUR_ERROR = 2 / Error in onboard processing",
    "HIERARCH MP_PHANTOM = 4 / Phantom pixel",
    "HIERARCH MP_REFERENCE = 5 / Reference pixel",
    "HIERARCH MP_NONFUNC = 6 / Permanently unusable",
    "HIERARCH MP_DICHROIC = 7 / Low efficiency due to dichroic",
    "HIERARCH MP_MISSING_DATA = 9 / Onboard data lost",
    "MP_HOT  =                   10 / Hot pixel",
    "MP_COLD =                   11 / Anomalously low signal",
    "HIERARCH MP_FULLSAMPLE = 12 / Pixel full sample history is available",
    "HIERARCH MP_PHANMISS = 14 / Phantom correction was not applied",
    "HIERARCH MP_NONLINEAR = 15 / Nonlinearity correction cannot be applied reliably",
    "HIERARCH MP_PERSIST = 17 / Persistent charge above threshold",
    "HIERARCH MP_OUTLIER = 19 / Pixel flagged by Detect Outliers",
    "HIERARCH MP_SOURCE = 21 / Pixel mapped to a known source",
)
FLAG_BITS = {
    "TRANSIENT": 0, "OVERFLOW": 1, "SUR_ERROR": 2, "PHANTOM": 4, "REFERENCE": 5, "NONFUNC": 6,
    "DICHROIC": 7, "MISSING_DATA": 9, "HOT": 10, "COLD": 11, "FULLSAMPLE": 12, "PHANMISS": 14,
    "NONLINEAR": 15, "PERSIST": 17, "OUTLIER": 19, "SOURCE": 21,
}
DEFINED_MASK = sum(1 << b for b in FLAG_BITS.values())
# Header per-flag counts (HIERARCH L2 N_<name>) and the flag each one counts.
COUNT_CARDS = {
    "OUTLIER": "OUTLIER", "TRANSIENT": "TRANSIENT", "OVERFLOW": "OVERFLOW", "SUR_ERROR": "SUR_ERROR",
    "PHANTOM": "PHANTOM", "REFERENCE": "REFERENCE", "NONFUNC": "NONFUNC", "DICHROIC": "DICHROIC",
    "MISSING": "MISSING_DATA", "FULLSAMPLE": "FULLSAMPLE", "PHANMISS": "PHANMISS",
}

if sys.byteorder != "little":  # pragma: no cover - the recipe targets little-endian hosts
    raise SystemExit("FATAL this recipe assumes a little-endian host")


class FitsError(ValueError):
    pass


def _value(raw: str):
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
    body = raw.split("/", 1)[0].strip()
    if body == "T":
        return True
    if body == "F":
        return False
    try:
        return int(body)
    except ValueError:
        pass
    try:
        return float(body.replace("D", "E"))
    except ValueError:
        return body


def read_header(buf: bytes, start: int) -> tuple[dict, list[str], int]:
    """Walk 2,880-byte blocks from `start` until END; return (cards, raw card list, data offset)."""
    cards: dict = {}
    raw: list[str] = []
    for b in range(MAX_HEADER_BLOCKS):
        lo = start + b * BLOCK
        block = buf[lo:lo + BLOCK]
        if len(block) < BLOCK:
            raise FitsError(f"header truncated at byte {lo}")
        for c in range(0, BLOCK, CARD):
            card = block[c:c + CARD].decode("ascii")
            key = card[:8].rstrip()
            if key == "END":
                if block[c + CARD:].strip(b" "):
                    raise FitsError("non-blank bytes after END")
                return cards, raw, lo + BLOCK
            raw.append(card)
            if key.startswith("HIERARCH"):
                rest = card[8:]
                if "=" in rest:
                    k, v = rest.split("=", 1)
                    cards["HIERARCH " + k.strip()] = _value(v)
                continue
            if card[8:10] == "= " and key not in ("COMMENT", "HISTORY", ""):
                if key in cards:
                    raise FitsError(f"duplicate card {key}")
                cards[key] = _value(card[10:])
    raise FitsError("END not found")


def walk_headers(buf: bytes) -> dict:
    """Parse PRIMARY and IMAGE headers from the start of a file."""
    primary, _, p_end = read_header(buf, 0)
    if primary.get("SIMPLE") is not True or primary.get("NAXIS") != 0 or primary.get("EXTEND") is not True:
        raise FitsError(f"unexpected PRIMARY header {primary}")
    image, _, data_offset = read_header(buf, p_end)
    if image.get("BITPIX") != -32 or image.get("NAXIS1") != NAXIS1 or image.get("NAXIS2") != NAXIS2 \
            or image.get("NAXIS") != 2 or image.get("PCOUNT") != 0 or image.get("GCOUNT") != 1:
        raise FitsError("IMAGE HDU geometry differs from 2040 x 2040 float32")
    return {"primary": primary, "image": image, "image_header_offset": p_end,
            "image_data_offset": data_offset, "flags_hdr_offset": data_offset + DATA_BYTES}


def check_exposure(info: dict, name: str) -> list[str]:
    """Regime violations of the PRIMARY/IMAGE headers (empty list = in regime)."""
    m = NAME_RE.match(name)
    if not m:
        return [f"file name {name!r} does not match the pinned naming pattern"]
    p, h = info["primary"], info["image"]
    bad = []
    expect = {
        "XTENSION": "IMAGE", "EXTNAME": "IMAGE", "BUNIT": "MJy / sr", "DETECTOR": 1,
        "DETCOORD": "sky", "L1DQAFLG": "Pass", "L2DQAFLG": "Pass", "HIERARCH NON_SURVEY": "False",
        "OBSID": f"{m['group']}_{m['obs']}_{m['exp']}", "JACTIVE": 2040, "KACTIVE": 2040,
    }
    for k, v in expect.items():
        if h.get(k) != v:
            bad.append(f"IMAGE {k}={h.get(k)!r} (expected {v!r})")
    if p.get("VERSION") != PIPELINE_VERSION:
        bad.append(f"PRIMARY VERSION={p.get('VERSION')!r} (expected {PIPELINE_VERSION!r})")
    if m["det"] != "1":
        bad.append("file name detector is not D1")
    xp = h.get("XPOSURE")
    if not isinstance(xp, float) or not 100.0 < xp < 130.0:
        bad.append(f"XPOSURE={xp!r} outside the nominal ~113.6 s survey exposure")
    return bad


def walk_flags(buf: bytes, start: int = 0) -> dict:
    """Parse the FLAGS extension header at `start`; return cards, raw cards and data offset."""
    cards, raw, data_offset = read_header(buf, start)
    return {"cards": cards, "raw": raw, "data_offset": data_offset, "header_len": data_offset - start}


def check_flags_header(fl: dict, image_cards: dict) -> list[str]:
    c = fl["cards"]
    bad = []
    expect = {"XTENSION": "IMAGE", "BITPIX": 32, "NAXIS": 2, "NAXIS1": NAXIS1, "NAXIS2": NAXIS2,
              "PCOUNT": 0, "GCOUNT": 1, "EXTNAME": "FLAGS", "EXTTYPE": "MASK", "BUNIT": ""}
    for k, v in expect.items():
        if c.get(k) != v:
            bad.append(f"FLAGS {k}={c.get(k)!r} (expected {v!r})")
    for k in ("BSCALE", "BZERO", "BLANK", "ZIMAGE", "ZBITPIX", "ZCMPTYPE"):
        if k in c:
            bad.append(f"FLAGS carries scaling/compression card {k}={c[k]!r}")
    block = tuple(r.rstrip() for r in fl["raw"]
                  if r.startswith(("HIERARCH MP_", "MP_", "EXTTYPE ", "BUNIT ")))
    if block != MASK_CARDS:
        bad.append(f"FLAGS bit-definition cards differ from the pinned QR2 l2b-v20 block: {block}")
    counts = {k[len("HIERARCH L2 N_"):] for k in c if k.startswith("HIERARCH L2 N_")}
    if counts != set(COUNT_CARDS):
        bad.append(f"FLAGS per-flag count cards {sorted(counts)} differ from {sorted(COUNT_CARDS)}")
    for k in ("DATE-OBS", "XPOSURE"):
        if c.get(k) != image_cards.get(k):
            bad.append(f"FLAGS {k}={c.get(k)!r} differs from IMAGE {image_cards.get(k)!r}")
    return bad


def decode_be_i32(data: bytes) -> array.array:
    """Big-endian int32 bytes -> native array('I') of the same 32-bit patterns (words checked >= 0 later)."""
    if len(data) != DATA_BYTES:
        raise FitsError(f"FLAGS data has {len(data)} bytes, expected {DATA_BYTES}")
    arr = array.array("i")
    arr.frombytes(data)
    arr.byteswap()
    if min(arr) < 0:
        raise FitsError("negative FLAGS word (sign bit set)")
    out = array.array("I")
    out.frombytes(arr.tobytes())
    return out


def word_stats(words: array.array) -> dict:
    hist = collections.Counter(words)
    n = len(words)
    bit_counts = [0] * 32
    for w, cnt in hist.items():
        x = w
        b = 0
        while x:
            if x & 1:
                bit_counts[b] += cnt
            x >>= 1
            b += 1
    modal_word, modal_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "value_count": n, "distinct_words": len(hist), "min_word": min(hist), "max_word": max(hist),
        "modal_word": modal_word, "modal_share": modal_count / n, "zero_share": hist.get(0, 0) / n,
        "nonzero_count": n - hist.get(0, 0),
        "undefined_bit_pixels": sum(cnt for w, cnt in hist.items() if w & ~DEFINED_MASK),
        "bit_counts": {name: bit_counts[b] for name, b in FLAG_BITS.items()},
        "entropy_bits": -sum((c / n) * math.log2(c / n) for c in hist.values()),
    }


def semantic_problems(st: dict, flags_cards: dict) -> list[str]:
    """Fatal problems: a file that fails these is invalid, not merely skipped."""
    bad = []
    if st["max_word"] >= WORD_LIMIT:
        bad.append(f"word {st['max_word']:#x} >= 2^22")
    if st["undefined_bit_pixels"]:
        bad.append(f"{st['undefined_bit_pixels']} pixels set bits outside the MP_* definitions")
    for cname, flag in COUNT_CARDS.items():
        want = flags_cards.get(f"HIERARCH L2 N_{cname}")
        got = st["bit_counts"][flag]
        if want != got:
            bad.append(f"bit {flag} set in {got} pixels but header N_{cname} = {want!r}")
    if st["distinct_words"] < MIN_DISTINCT_WORDS:
        bad.append(f"only {st['distinct_words']} distinct words")
    if st["nonzero_count"] == 0:
        bad.append("all-zero FLAGS image")
    return bad


def content_rule_ok(st: dict) -> bool:
    return st["modal_share"] < MODAL_SHARE_MAX


def galactic(ra_deg: float, dec_deg: float) -> tuple[float, float]:
    """ICRS (J2000) -> galactic l, b in degrees (IAU 1958 pole, J2000 constants)."""
    ra_gp, dec_gp, l_ncp = math.radians(192.85948), math.radians(27.12825), 122.93192
    ra, dec = math.radians(ra_deg), math.radians(dec_deg)
    sb = math.sin(dec) * math.sin(dec_gp) + math.cos(dec) * math.cos(dec_gp) * math.cos(ra - ra_gp)
    b = math.degrees(math.asin(max(-1.0, min(1.0, sb))))
    y = math.cos(dec) * math.sin(ra - ra_gp)
    x = math.sin(dec) * math.cos(dec_gp) - math.cos(dec) * math.sin(dec_gp) * math.cos(ra - ra_gp)
    l_deg = (l_ncp - math.degrees(math.atan2(y, x))) % 360.0
    return l_deg, b


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
