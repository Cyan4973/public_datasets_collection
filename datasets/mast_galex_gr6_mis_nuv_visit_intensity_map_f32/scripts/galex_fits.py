#!/usr/bin/env python3
"""Shared pure-stdlib helpers for the GALEX GR6 MIS NUV -nd-int recipe.

Used by discover.sh (header regime on a ranged gzip prefix), download.sh
(semantic payload validation) and build.py (decode). verify.py deliberately
re-implements its own card walker and byte swap instead of importing this.
"""
import array
import gzip
import hashlib
import math
import sys
import zlib

BLOCK = 2880
CARD = 80
NAXIS = 3840
DATA_BYTES = NAXIS * NAXIS * 4  # 58,982,400 = 20,480 FITS blocks, no padding
EXPTIME_MIN = 1300.0
EXPTIME_MAX = 1800.0
SOURCES_COLUMNS = [
    "name", "key", "url", "etag", "object_size", "last_modified", "tile", "visit",
    "exptime", "grelease", "obs_date", "ra_cent", "dec_cent", "glon", "glat",
    "header_bytes", "header_sha256",
]


def parse_header(buf):
    """Walk primary-HDU header cards to END. Returns (dict, header_bytes, raw_cards)."""
    cards = {}
    off = 0
    while True:
        if off + BLOCK > len(buf):
            raise ValueError("truncated FITS header (no END card in available bytes)")
        block = buf[off:off + BLOCK]
        off += BLOCK
        for i in range(0, BLOCK, CARD):
            card = block[i:i + CARD].decode("ascii")
            key = card[:8].rstrip()
            if key == "END":
                return cards, off, buf[:off]
            if card[8:10] != "= ":
                continue
            val = card[10:].strip()
            if val.startswith("'"):
                val = val[1:].split("'", 1)[0].rstrip()
            else:
                val = val.split("/", 1)[0].strip()
            if key in cards and key not in ("CONTINUE",):
                raise ValueError(f"duplicate header keyword {key}")
            cards[key] = val


def galactic(ra_deg, dec_deg):
    """J2000 equatorial -> galactic (l, b) in degrees (IAU 1958 pole/node)."""
    ra = math.radians(ra_deg)
    dec = math.radians(dec_deg)
    ra_gp = math.radians(192.85948)
    dec_gp = math.radians(27.12825)
    l_ncp = math.radians(122.93192)
    sb = math.sin(dec) * math.sin(dec_gp) + math.cos(dec) * math.cos(dec_gp) * math.cos(ra - ra_gp)
    b = math.asin(max(-1.0, min(1.0, sb)))
    y = math.cos(dec) * math.sin(ra - ra_gp)
    x = math.sin(dec) * math.cos(dec_gp) - math.cos(dec) * math.sin(dec_gp) * math.cos(ra - ra_gp)
    lon = (math.degrees(l_ncp - math.atan2(y, x))) % 360.0
    return lon, math.degrees(b)


def check_regime(h, tile, nax=NAXIS):
    """Raise ValueError unless the header is a GR6 MIS NUV single-visit -nd-int map."""
    def need(cond, msg):
        if not cond:
            raise ValueError(msg)
    need(h.get("SIMPLE") == "T", "SIMPLE != T")
    need(h.get("BITPIX") == "-32", f"BITPIX={h.get('BITPIX')}")
    need(h.get("NAXIS") == "2", f"NAXIS={h.get('NAXIS')}")
    need(h.get("NAXIS1") == str(nax) and h.get("NAXIS2") == str(nax),
         f"NAXIS1/2={h.get('NAXIS1')}/{h.get('NAXIS2')}")
    need(float(h.get("BSCALE", "1")) == 1.0, f"BSCALE={h.get('BSCALE')}")
    need(float(h.get("BZERO", "0")) == 0.0, f"BZERO={h.get('BZERO')}")
    need("BLANK" not in h, "BLANK present")
    need(h.get("BAND") == "1", f"BAND={h.get('BAND')} (1 = NUV)")
    need(h.get("DIRECT") == "1" and h.get("GRISM") == "0", "not a direct (non-grism) image")
    need(h.get("MPSTYPE") == "MIS", f"MPSTYPE={h.get('MPSTYPE')}")
    need(h.get("VISIT") == "1", f"VISIT={h.get('VISIT')}")
    need(h.get("TILE") == tile, f"TILE={h.get('TILE')} != {tile}")
    need(h.get("OBJECT") == f"{tile}_0001", f"OBJECT={h.get('OBJECT')}")
    need(h.get("GRELEASE", "").startswith("ops-v7"), f"GRELEASE={h.get('GRELEASE')}")
    exptime = float(h["EXPTIME"])
    need(EXPTIME_MIN <= exptime <= EXPTIME_MAX, f"EXPTIME={exptime} outside MIS depth window")
    return exptime


def decode_le(buf, header_bytes, nax=NAXIS):
    """Return the primary data unit as little-endian float32 bytes (bit-exact)."""
    n = nax * nax * 4
    raw = buf[header_bytes:header_bytes + n]
    if len(raw) != n:
        raise ValueError(f"truncated data unit: {len(raw)} of {n} bytes")
    a = array.array("f")
    if a.itemsize != 4:
        raise RuntimeError("platform float is not 4 bytes")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()
    return a.tobytes()


def header_from_gz_prefix(path):
    """Decompress whatever a ranged gzip prefix yields and parse the header."""
    data = open(path, "rb").read()
    dobj = zlib.decompressobj(16 + zlib.MAX_WBITS)
    text = dobj.decompress(data)
    return parse_header(text)


def load_gz(path):
    with gzip.open(path, "rb") as fh:
        return fh.read()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        if head != SOURCES_COLUMNS:
            raise ValueError(f"unexpected sources.tsv header {head}")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows
