"""Shared helpers for the Hinode SOT/FG BFI Ca II H level-0 recipe (pure stdlib).

File layout of every selected SDAC level-0 FG file (4,216,320 bytes):
  primary header   5 x 2880 bytes (END card inside block 5)        offset       0
  primary data     2048 x 1024 big-endian int16 = 4,194,304 bytes  offset  14,400
  zero padding     to the next 2880 boundary (1,856 bytes)          offset 4,208,704
  DUMP extension   XTENSION='DUMP', BITPIX 8, NAXIS1 560: 1 header block + 1 data block
                                                                     offset 4,210,560
"""

from __future__ import annotations

import re
import struct

BLOCK = 2880
NX, NY = 2048, 1024
NPIX = NX * NY
DATA_BYTES = NPIX * 2
FILE_SIZE = 4216320
HEADER_BLOCKS = 5
DATA_OFFSET = HEADER_BLOCKS * BLOCK
EXT_OFFSET = DATA_OFFSET + ((DATA_BYTES + BLOCK - 1) // BLOCK) * BLOCK  # 4,210,560
HEADER_PROBE_BYTES = DATA_OFFSET  # discovery range-reads exactly the primary header

KEY_RE = re.compile(
    r"^sdac/hinode/sot/level0/(\d{4})/(\d{2})/(\d{2})/FG/H(\d{2})00/FG(\d{8})_(\d{6})\.(\d)\.fits$"
)

# Exact header regime. String values compare after stripping quotes/trailing blanks,
# numeric values compare as floats.
REGIME_STR = {
    "SIMPLE": "T",
    "EXTEND": "T",
    "TELESCOP": "HINODE",
    "INSTRUME": "SOT/WB",
    "DATATYPE": "SCI",
    "OBS_TYPE": "FG (simple)",
    "WAVE": "Ca II H line",
    "FGMODE": "shuttered",
}
REGIME_NUM = {
    "BITPIX": 16,
    "NAXIS": 2,
    "NAXIS1": NX,
    "NAXIS2": NY,
    "DATA_LEV": 0,
    "DARKFLAG": 0,
    "WAVEID": 2,
    "CAMSSUM": 2,
    "CAMPSUM": 2,
    "FGBINX": 1,
    "FGBINY": 1,
    "FGCCDIX0": 0,
    "FGCCDIX1": 4095,
    "FGCCDIY0": 0,
    "FGCCDIY1": 2047,
    "CAMGAIN": 2,
    "CAMAMP": 0,
    "FGNINT": 1,
    "EXPTIME": 0.2048,
    "BITCOMP1": 6,
    "IMGCOMP1": 7,
    "QTABLE1": 3,
    "PIXCNTI": NPIX,
    "PERCENTD": 100.0,
}
FORBIDDEN = ("BZERO", "BSCALE", "BLANK")
NOT_IN = {"SAA": "IN", "HLZ": "IN"}

# Data regime (applied by build.py / verify.py; frames failing it are dropped, not fatal).
MIN_DISTINCT = 256
MAX_DOMINANT_FRACTION = 0.05
MAX_ZERO_FRACTION = 0.001
MIN_MEDIAN = 200


def parse_cards(blob: bytes, start: int = 0) -> tuple[dict, int]:
    """Parse FITS cards from `start` until END. Returns (header dict, offset after the header blocks)."""
    h: dict = {}
    i = start
    while True:
        if i + 80 > len(blob):
            raise ValueError("END card not found")
        card = blob[i:i + 80].decode("ascii", "replace")
        if card.startswith("END") and card[3:].strip() == "":
            end = i
            break
        key = card[:8].strip()
        if card[8:10] == "= " and key and key not in h:
            raw = card[10:]
            if raw.lstrip().startswith("'"):
                body = raw.lstrip()[1:]
                j = body.find("'")
                h[key] = body[:j].rstrip() if j >= 0 else body.rstrip()
            else:
                h[key] = raw.split("/", 1)[0].strip()
        i += 80
    after = start + ((end - start) // BLOCK + 1) * BLOCK
    return h, after


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def regime_problems(h: dict) -> list[str]:
    p = []
    for k, want in REGIME_STR.items():
        if h.get(k) != want:
            p.append(f"{k}={h.get(k)!r}")
    for k, want in REGIME_NUM.items():
        v = _num(h.get(k))
        if v is None or abs(v - want) > 1e-6 * max(1.0, abs(want)):
            p.append(f"{k}={h.get(k)!r}")
    for k in FORBIDDEN:
        if k in h:
            p.append(f"{k} present")
    for k, bad in NOT_IN.items():
        if h.get(k) == bad:
            p.append(f"{k}={bad}")
    return p


def key_matches_header(key: str, h: dict) -> bool:
    m = KEY_RE.match(key)
    if not m:
        return False
    y, mo, d, hh, ymd, hms, _ = m.groups()
    dobs = str(h.get("DATE_OBS", ""))
    want = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}T{hms[:2]}:{hms[2:4]}:{hms[4:]}"
    return ymd == f"{y}{mo}{d}" and hms[:2] == hh and dobs.startswith(want)


def check_layout(blob: bytes) -> dict:
    """Validate the whole-file layout; return the primary header. Raises ValueError."""
    if len(blob) != FILE_SIZE:
        raise ValueError(f"size {len(blob)} != {FILE_SIZE}")
    h, off = parse_cards(blob, 0)
    if off != DATA_OFFSET:
        raise ValueError(f"primary header ends at {off}, expected {DATA_OFFSET}")
    pad = blob[DATA_OFFSET + DATA_BYTES:EXT_OFFSET]
    if pad.strip(b"\x00"):
        raise ValueError("non-zero primary data padding")
    x, xoff = parse_cards(blob, EXT_OFFSET)
    if x.get("XTENSION") != "DUMP" or _num(x.get("BITPIX")) != 8 or _num(x.get("NAXIS")) != 1:
        raise ValueError(f"unexpected extension {x.get('XTENSION')!r}")
    n1 = int(_num(x.get("NAXIS1")) or -1)
    if n1 < 0 or xoff + ((n1 + BLOCK - 1) // BLOCK) * BLOCK != FILE_SIZE:
        raise ValueError("extension size does not close the file")
    return h


def decode_pixels(blob: bytes) -> tuple:
    return struct.unpack(f">{NPIX}h", blob[DATA_OFFSET:DATA_OFFSET + DATA_BYTES])


def to_le_bytes(px) -> bytes:
    return struct.pack(f"<{NPIX}h", *px)


def frame_metrics(px) -> dict:
    counts: dict = {}
    for v in px:
        counts[v] = counts.get(v, 0) + 1
    dom_v, dom_n = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    # median from the histogram
    half = NPIX // 2
    acc = 0
    med = None
    for v in sorted(counts):
        acc += counts[v]
        if acc > half:
            med = v
            break
    const_rows = sum(1 for r in range(NY) if len(set(px[r * NX:(r + 1) * NX])) == 1)
    return {
        "min": min(counts), "max": max(counts), "distinct": len(counts),
        "dominant_value": dom_v, "dominant_fraction": dom_n / NPIX,
        "zero_fraction": counts.get(0, 0) / NPIX, "median": med,
        "negative_count": sum(n for v, n in counts.items() if v < 0),
        "const_rows": const_rows,
    }


def data_problems(m: dict) -> list[str]:
    r = []
    if m["distinct"] < MIN_DISTINCT:
        r.append("too_few_distinct")
    if m["dominant_fraction"] > MAX_DOMINANT_FRACTION:
        r.append("dominant_value")
    if m["zero_fraction"] > MAX_ZERO_FRACTION:
        r.append("zero_fill")
    if m["negative_count"]:
        r.append("negative_values")
    if m["median"] is None or m["median"] < MIN_MEDIAN:
        r.append("dark_or_occulted")
    if m["const_rows"]:
        r.append("constant_rows")
    return r
