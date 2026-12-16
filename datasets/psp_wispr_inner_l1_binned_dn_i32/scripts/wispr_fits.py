"""Shared constants and a pure-stdlib FITS header reader for the WISPR-Inner L1 recipe.

Used by discover.py (authoring), check_payload.py (download), build.py and selftest.py.
verify.py deliberately re-implements header walking and decoding instead of importing
this module.
"""

from __future__ import annotations

import re

DATASET_ID = "psp_wispr_inner_l1_binned_dn_i32"
BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com"
PREFIX = "sdac/psp_wispr/fits/L1/"

NX = 960            # NAXIS1 (fastest axis)
NY = 1024           # NAXIS2
NPIX = NX * NY
BLOCK = 2880
DATA_BYTES = NPIX * 4                                # 3,932,160
HEADER_SIZE = 7 * BLOCK                              # 20,160: the header ends in block 7
FILE_SIZE = HEADER_SIZE + -(-DATA_BYTES // BLOCK) * BLOCK   # 3,954,240
PAD_BYTES = FILE_SIZE - HEADER_SIZE - DATA_BYTES     # 1,920 zero bytes
NSUMEXP = 5
DSATVAL = 524287

KEY_RE = re.compile(
    r"^sdac/psp_wispr/fits/L1/(20\d{6})/psp_L1_wispr_(20\d{6})T(\d{6})_V1_(\d{4})\.fits$")

# Exact header values required of every pinned frame (string values compared stripped).
REQUIRED = {
    "SIMPLE": True,
    "BITPIX": 32,
    "NAXIS": 2,
    "NAXIS1": NX,
    "NAXIS2": NY,
    "LEVEL": "L1",
    "VERSION": 1,
    "INSTRUME": "WISPR",
    "OBSRVTRY": "Parker Solar Probe",
    "DETECTOR": 1,
    "NBIN1": 2,
    "NBIN2": 2,
    "NSUMEXP": NSUMEXP,
    "NSUMBAD": 0,
    "COMPRESS": "Lossless",
    "BUNIT": "DN",
    "DSATVAL": DSATVAL,
    "RECTIFY": True,
    "GAINMODE": "LOW",
    "GAINCMD": 8,
    "OFFSET": 2238,
    "IPBITSPP": 19,
    "READOUT0": 3,
    "CAMERA": "FMCFMD",
}
REQUIRED_FLOAT = {"NBIN": 4.0, "BSCALE": 1.0, "BZERO": 0.0}


def _value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1:end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip()
    v = raw.split("/", 1)[0].strip()
    if v == "T":
        return True
    if v == "F":
        return False
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v.replace("D", "E"))
    except ValueError:
        return v


def parse_header(blob: bytes) -> tuple[dict, list[str], int]:
    """Return (keywords, HISTORY lines, data offset). Raises ValueError on malformed input."""
    h: dict = {}
    hist: list[str] = []
    pos = 0
    while pos + 80 <= len(blob):
        card = blob[pos:pos + 80].decode("ascii")
        pos += 80
        key = card[:8].rstrip()
        if key == "END":
            return h, hist, -(-pos // BLOCK) * BLOCK
        if key == "HISTORY":
            hist.append(card[8:].strip())
        elif card[8:10] == "= ":
            if key in h:
                raise ValueError(f"duplicate keyword {key}")
            h[key] = _value(card[10:])
    raise ValueError("FITS END card not found")


def regime_problems(h: dict) -> list[str]:
    probs = []
    for k, v in REQUIRED.items():
        if h.get(k) != v:
            probs.append(f"{k}={h.get(k)!r}")
    for k, v in REQUIRED_FLOAT.items():
        x = h.get(k)
        if not isinstance(x, (int, float)) or isinstance(x, bool) or float(x) != v:
            probs.append(f"{k}={x!r}")
    if "EXTEND" in h and h["EXTEND"] is not False:
        probs.append("EXTEND set")
    if not isinstance(h.get("DATAZER"), int) or h["DATAZER"] != 0:
        probs.append(f"DATAZER={h.get('DATAZER')!r}")
    if not isinstance(h.get("DATAMAX"), (int, float)) or h["DATAMAX"] <= 65535:
        probs.append(f"DATAMAX={h.get('DATAMAX')!r}")
    return probs


def key_matches_header(key: str, h: dict) -> bool:
    m = KEY_RE.match(key)
    if not m:
        return False
    d = str(h.get("DATE-OBS", ""))
    # The filename stamp is the commanded start; DATE-OBS lags it by a few seconds.
    return m.group(1) == m.group(2) and d[:10].replace("-", "") == m.group(2) \
        and h.get("FILENAME") == key.rsplit("/", 1)[1]
