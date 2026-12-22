"""Minimal pure-stdlib FITS reader for RXTE PCA Standard-1b (XTE_SA) files.

Used by discover.py, check_payload.py and build.py.  verify.sh carries its
own independent reader and does not import this module.

Only what the recipe needs: header card parsing (with the OGIP CONTINUE
long-string convention), HDU walking, the FITS CHECKSUM convention, the
pinned Standard-1b regime check and extraction of the XeCntPcu2 column.
"""
from __future__ import annotations

import array
import re
import struct
import sys

BLOCK = 2880
DATAMODE = "Standard1b"
PCU2_COLUMN = "XeCntPcu2"
PCU2_TDDES = "D[2] & E[X1L^X1R^X2L^X2R^X3L^X3R] & C[0~255] & T[0.0;0.125;1024]"
BINS_PER_ROW = 1024
TZERO = 32768

# Pinned XTE_SA column layout (TTYPE:TFORM) of every accepted file.
LAYOUT = (
    ["Time:D"]
    + [f"XeCntPcu{i}:1024I" for i in range(5)]
    + ["RemainingCnt:1024I", "VpCnt:1024I", "VLECnt:1024I"]
    + [f"Cal{lay}SpecPcu{p}:256I" for p in range(5) for lay in ("X1L", "X1R", "X2L", "X2R", "X3L", "X3R")]
    + ["Spillage:B", "ModeSpecific:B"]
)
NAXIS1 = 31754
WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16}

# PCA high-voltage gain epochs (start times, MJD TT approximately; boundaries
# from the RXTE GOF PCA epoch table).  Epoch 1 precedes all GRS 1915+105 data.
EPOCHS = [(0.0, 1), (50163.7729, 2), (50188.9618, 3), (51259.7340, 4), (51677.0, 5)]


class NeedMore(Exception):
    """Raised when a header runs past the end of a truncated buffer."""


def _value(raw: str) -> str:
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
    return raw.split("/", 1)[0].strip()


def parse_header(buf: bytes, pos: int) -> tuple[dict, int]:
    """Parse one header starting at pos; return (cards, data_start)."""
    kv: dict[str, str] = {}
    last = None
    while True:
        if pos + BLOCK > len(buf):
            raise NeedMore(pos)
        blk = buf[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, 80):
            card = blk[i:i + 80].decode("ascii", "replace")
            key = card[:8].strip()
            if key == "END":
                return kv, pos
            if key == "CONTINUE" and last is not None:
                kv[last] = kv[last].rstrip("&") + _value(card[8:])
                continue
            if card[8:10] == "= ":
                kv[key] = _value(card[10:])
                last = key
            else:
                last = None


def data_size(kv: dict) -> int:
    naxis = int(kv.get("NAXIS", "0"))
    if naxis == 0:
        return 0
    n = abs(int(kv["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        n *= int(kv[f"NAXIS{i}"])
    return n + int(kv.get("PCOUNT", "0"))


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def iter_hdus(buf: bytes):
    """Yield (header_start, kv, data_start, data_len) for each complete HDU."""
    pos = 0
    while pos < len(buf):
        kv, dstart = parse_header(buf, pos)
        n = data_size(kv)
        yield pos, kv, dstart, n
        pos = dstart + padded(n)


def ones_sum(data: bytes) -> int:
    """32-bit ones-complement sum of big-endian words (FITS checksum)."""
    if len(data) % 4:
        data = data + b"\0" * (4 - len(data) % 4)
    a = array.array("I")
    if a.itemsize != 4:
        raise RuntimeError("array 'I' is not 32-bit on this platform")
    a.frombytes(data)
    if sys.byteorder == "little":
        a.byteswap()
    s = sum(a)
    while s >> 32:
        s = (s & 0xFFFFFFFF) + (s >> 32)
    return s


def hdu_checksum_ok(buf: bytes, hstart: int, dstart: int, dlen: int) -> bool:
    """True if the HDU (header+padded data) sums to -0 (all ones)."""
    return ones_sum(buf[hstart:dstart + padded(dlen)]) == 0xFFFFFFFF


def columns(kv: dict) -> list[tuple[str, str, int, int]]:
    """Return [(ttype, tform, offset, width)] for a BINTABLE header."""
    out = []
    off = 0
    for i in range(1, int(kv["TFIELDS"]) + 1):
        ttype = kv[f"TTYPE{i}"].strip()
        tform = kv[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCM])", tform)
        if not m:
            raise ValueError(f"unsupported TFORM {tform}")
        rep = int(m.group(1) or "1")
        code = m.group(2)
        w = (rep + 7) // 8 if code == "X" else rep * WIDTH[code]
        out.append((ttype, tform, off, w))
        off += w
    return out


def norm_object(obj: str) -> str:
    return re.sub(r"[\s_]", "", obj).upper()


def regime_errors(kv: dict, obsid: str | None = None) -> list[str]:
    """Return the list of pinned-regime violations of an XTE_SA header."""
    err = []

    def want(key, val):
        got = kv.get(key, "<missing>").strip()
        if got != val:
            err.append(f"{key}={got!r} expected {val!r}")

    want("XTENSION", "BINTABLE")
    want("EXTNAME", "XTE_SA")
    want("TELESCOP", "XTE")
    want("INSTRUME", "PCA")
    want("DATAMODE", DATAMODE)
    want("HDUCLAS1", "ARRAY")
    want("HDUCLAS2", "TOTAL")
    want("HDUCLAS3", "COUNT")
    try:
        if float(kv.get("TIMEDEL", "nan")) != 128.0:
            err.append(f"TIMEDEL={kv.get('TIMEDEL')} expected 128")
    except ValueError:
        err.append("TIMEDEL unparsable")
    if not norm_object(kv.get("OBJECT", "")).startswith("GRS1915"):
        err.append(f"OBJECT={kv.get('OBJECT')!r} is not GRS 1915+105")
    if obsid is not None and kv.get("OBS_ID", "").strip() != obsid:
        err.append(f"OBS_ID={kv.get('OBS_ID')!r} expected {obsid}")
    try:
        cols = columns(kv)
    except (KeyError, ValueError) as exc:
        return err + [f"column layout unreadable: {exc}"]
    layout = [f"{t}:{f}" for t, f, _, _ in cols]
    if layout != LAYOUT:
        err.append("XTE_SA column layout differs from the pinned 41-column Standard-1b layout")
        return err
    if int(kv.get("NAXIS1", "0")) != NAXIS1:
        err.append(f"NAXIS1={kv.get('NAXIS1')} expected {NAXIS1}")
    idx = layout.index(f"{PCU2_COLUMN}:1024I") + 1
    if kv.get(f"TZERO{idx}", "").strip() not in ("32768", "32768.0", "3.2768E+04", "3.2768E4"):
        err.append(f"TZERO{idx}={kv.get(f'TZERO{idx}')!r} expected 32768")
    if f"TSCAL{idx}" in kv and float(kv[f"TSCAL{idx}"]) != 1.0:
        err.append(f"TSCAL{idx} present and != 1")
    if f"TNULL{idx}" in kv:
        err.append(f"TNULL{idx} present")
    if kv.get(f"TDDES{idx}", "").strip() != PCU2_TDDES:
        err.append(f"TDDES{idx}={kv.get(f'TDDES{idx}')!r} expected {PCU2_TDDES!r}")
    if kv.get(f"TUNIT{idx}", "").strip() != "count":
        err.append(f"TUNIT{idx}={kv.get(f'TUNIT{idx}')!r} expected 'count'")
    return err


def pcu2_offset() -> int:
    off = 0
    for item in LAYOUT:
        name, form = item.split(":")
        if name == PCU2_COLUMN:
            return off
        m = re.fullmatch(r"(\d*)([A-Z])", form)
        off += int(m.group(1) or "1") * WIDTH[m.group(2)]
    raise KeyError(PCU2_COLUMN)


PCU2_OFFSET = pcu2_offset()  # 4104


def find_xte_sa(buf: bytes):
    """Return (hstart, kv, dstart, dlen, hdu_index) of the XTE_SA HDU."""
    found = None
    for k, (hstart, kv, dstart, dlen) in enumerate(iter_hdus(buf)):
        if kv.get("EXTNAME", "").strip() == "XTE_SA":
            if found is not None:
                raise ValueError("more than one XTE_SA HDU")
            found = (hstart, kv, dstart, dlen, k)
    if found is None:
        raise ValueError("no XTE_SA HDU")
    return found


def read_rows(buf: bytes, kv: dict, dstart: int):
    """Yield (time, pcu2_values_list) per row; values are uint16 (raw+32768)."""
    naxis1 = int(kv["NAXIS1"])
    naxis2 = int(kv["NAXIS2"])
    fmt = ">" + "h" * BINS_PER_ROW
    for r in range(naxis2):
        row = dstart + r * naxis1
        (t,) = struct.unpack_from(">d", buf, row)
        raw = struct.unpack_from(fmt, buf, row + PCU2_OFFSET)
        yield t, [v + TZERO for v in raw]


def mjd_tt(kv: dict, met: float) -> float:
    mjdref = float(kv.get("MJDREFI", "49353")) + float(kv.get("MJDREFF", "0.000696574074"))
    return mjdref + (met + float(kv.get("TIMEZERO", "0"))) / 86400.0


def gain_epoch(mjd: float) -> int:
    ep = 1
    for start, e in EPOCHS:
        if mjd >= start:
            ep = e
    return ep
