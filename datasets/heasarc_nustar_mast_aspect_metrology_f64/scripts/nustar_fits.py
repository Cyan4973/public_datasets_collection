#!/usr/bin/env python3
"""Minimal pure-stdlib FITS helpers for NuSTAR nu<obsid>_mast.fits(.gz) files.

The MAST_ASPECT binary table written by numetrology (NuSTARDAS) has
NAXIS1 = 64 and three fields: TIME 1D (s), T_FBOB 3D (mm), Q_FBOB 4D, i.e.
eight big-endian IEEE-754 doubles per row:
  [0] TIME  [1] T_FBOB_x [2] T_FBOB_y [3] T_FBOB_z
  [4] Q_FBOB_x [5] Q_FBOB_y [6] Q_FBOB_z [7] Q_FBOB_w
"""

import gzip
import struct
import zlib

DATASET_ID = "heasarc_nustar_mast_aspect_metrology_f64"
BASE_URL = "https://heasarc.gsfc.nasa.gov/FTP/nustar/data/obs/"
BLOCK = 2880

# Pinned cadence (seconds between consecutive MAST_ASPECT rows).
CADENCE_S = 0.25
CADENCE_TOL = 1e-3
# Minimum fraction of row-to-row TIME steps equal to the cadence.
MIN_CADENCE_SHARE = 0.99
MIN_ROWS = 10000
MAX_ROWS = 200000
TZ_CONST = 10545.8768

EXPECTED_TTYPES = ("TIME", "T_FBOB", "Q_FBOB")
EXPECTED_TFORMS = ("1D", "3D", "4D")


class FitsError(Exception):
    pass


def parse_header(buf, off):
    """Parse one FITS header starting at off. Returns (cards dict, data offset)."""
    cards = {}
    order = []
    while True:
        if off + BLOCK > len(buf):
            raise FitsError("truncated header at %d" % off)
        blk = buf[off:off + BLOCK]
        off += BLOCK
        done = False
        for i in range(36):
            card = blk[i * 80:(i + 1) * 80].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                done = True
                break
            if card[8:10] == "= ":
                val = card[10:]
                if val.lstrip().startswith("'"):
                    s = val.lstrip()[1:]
                    j = s.find("'")
                    while j >= 0 and s[j + 1:j + 2] == "'":
                        j = s.find("'", j + 2)
                    val = s[:j].rstrip() if j >= 0 else s.rstrip()
                else:
                    val = val.split("/")[0].strip()
                cards[key] = val
                order.append(key)
        if done:
            break
    return cards, off


def data_size(cards):
    naxis = int(cards.get("NAXIS", "0"))
    if naxis == 0:
        return 0
    n = abs(int(cards["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        n *= int(cards["NAXIS%d" % i])
    return n + int(cards.get("PCOUNT", "0"))


def iter_hdus(buf, stop_on_truncation=False):
    off = 0
    while off < len(buf):
        if stop_on_truncation and off + BLOCK > len(buf):
            return
        hdr_start = off
        cards, doff = parse_header(buf, off)
        size = data_size(cards)
        yield cards, hdr_start, doff, size
        off = doff + (size + BLOCK - 1) // BLOCK * BLOCK


def ones_complement_sum(data, acc=0):
    """32-bit ones-complement sum of big-endian words (FITS checksum convention)."""
    n = len(data)
    if n % 4:
        data = data + b"\0" * (4 - n % 4)
    total = acc
    step = 1 << 20
    for i in range(0, len(data), step):
        chunk = data[i:i + step]
        total += sum(struct.unpack(">%dI" % (len(chunk) // 4), chunk))
    while total >> 32:
        total = (total & 0xFFFFFFFF) + (total >> 32)
    return total


def check_mast_header(cards, where):
    if cards.get("XTENSION") != "BINTABLE":
        raise FitsError("%s: MAST_ASPECT is not a BINTABLE" % where)
    if cards.get("NAXIS1") != "64" or cards.get("TFIELDS") != "3":
        raise FitsError("%s: unexpected NAXIS1/TFIELDS %s/%s" % (where, cards.get("NAXIS1"), cards.get("TFIELDS")))
    for i, (tt, tf) in enumerate(zip(EXPECTED_TTYPES, EXPECTED_TFORMS), start=1):
        if cards.get("TTYPE%d" % i, "").strip() != tt or cards.get("TFORM%d" % i, "").strip() != tf:
            raise FitsError("%s: column %d is %s/%s, expected %s/%s" % (
                where, i, cards.get("TTYPE%d" % i), cards.get("TFORM%d" % i), tt, tf))
        for k in ("TSCAL%d" % i, "TZERO%d" % i):
            if k in cards:
                raise FitsError("%s: scaled column %s" % (where, k))
    if cards.get("TUNIT2", "").strip() != "mm":
        raise FitsError("%s: T_FBOB unit is %r" % (where, cards.get("TUNIT2")))
    if cards.get("TELESCOP", "").strip() != "NuSTAR":
        raise FitsError("%s: TELESCOP %r" % (where, cards.get("TELESCOP")))


def find_mast(buf, where, verify_checksums=True):
    """Return (primary cards, mast cards, data offset, nrows); validate checksums."""
    prim = None
    for cards, hstart, doff, size in iter_hdus(buf):
        if prim is None:
            prim = cards
        if verify_checksums and "CHECKSUM" in cards:
            padded = (size + BLOCK - 1) // BLOCK * BLOCK
            dsum = ones_complement_sum(buf[doff:doff + padded])
            if "DATASUM" in cards and int(cards["DATASUM"].strip()) != dsum:
                raise FitsError("%s: DATASUM mismatch in HDU %s" % (where, cards.get("EXTNAME")))
            hsum = ones_complement_sum(buf[hstart:doff], dsum)
            if hsum != 0xFFFFFFFF:
                raise FitsError("%s: CHECKSUM failure in HDU %s" % (where, cards.get("EXTNAME")))
        if cards.get("EXTNAME", "").strip() == "MAST_ASPECT":
            check_mast_header(cards, where)
            nrows = int(cards["NAXIS2"])
            if doff + 64 * nrows > len(buf):
                raise FitsError("%s: truncated MAST_ASPECT data" % where)
            return prim, cards, doff, nrows
    raise FitsError("%s: no MAST_ASPECT extension" % where)


def read_mast(path, verify_checksums=True):
    with open(path, "rb") as fh:
        raw = fh.read()
    buf = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
    prim, cards, doff, nrows = find_mast(buf, path, verify_checksums)
    vals = struct.unpack(">%dd" % (8 * nrows), buf[doff:doff + 64 * nrows])
    cols = [vals[i::8] for i in range(8)]
    return prim, cards, cols


def cadence_stats(times):
    n = len(times)
    good = sum(1 for i in range(n - 1) if abs(times[i + 1] - times[i] - CADENCE_S) <= CADENCE_TOL)
    nonincr = sum(1 for i in range(n - 1) if times[i + 1] <= times[i])
    return good, nonincr


def probe_prefix(gz_prefix):
    """Decode as much of a gzip prefix as possible; return (prim, mast cards, first rows)."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    buf = d.decompress(gz_prefix)
    prim = None
    for cards, hstart, doff, size in iter_hdus(buf, stop_on_truncation=True):
        if prim is None:
            prim = cards
        if cards.get("EXTNAME", "").strip() == "MAST_ASPECT":
            avail = min(int(cards["NAXIS2"]), (len(buf) - doff) // 64)
            vals = struct.unpack(">%dd" % (8 * avail), buf[doff:doff + 64 * avail])
            return prim, cards, [vals[i::8] for i in range(8)]
        if doff + size > len(buf):
            break
    raise FitsError("MAST_ASPECT header not within prefix")
