#!/usr/bin/env python3
"""Pure-stdlib reader for HST COS FUV raw time-tag files (<rootname>_rawtag_a.fits).

Layout (COS Data Handbook, ch. 2.4 "Raw TIME-TAG data"): an empty primary HDU,
an EVENTS BINTABLE (TIME 1E s, RAWX 1I, RAWY 1I, PHA 1B; big-endian rows) and a
GTI BINTABLE of good-time intervals.  Columns are located by TTYPE name, row
offsets are computed from the TFORMs, never hard-coded.

Only the EVENTS.TIME column is decoded for output.
"""
from __future__ import annotations

import math
import re
import struct

BLOCK = 2880
TICK = 0.032  # COS TIME-TAG clock resolution, seconds
MIN_EVENTS = 100_000
# Event clocks run a few ticks past the nominal EXPTIME (observed 0.15-0.23 s on 2009
# exposures whose EXPEND-EXPSTART equals EXPTIME); allow 1 s (~31 ticks) of end slack.
END_SLACK = 1.0

_TFORM_RE = re.compile(r"^\s*(\d*)([LXBIJKAEDCMPQ])")
_TFORM_BYTES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}


class RawtagError(Exception):
    pass


def _value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and end + 1 < len(raw) and raw[end + 1] == "'":
            end = raw.find("'", end + 2)
        if end == -1:
            raise RawtagError(f"unterminated string card value {raw!r}")
        return raw[1:end].replace("''", "'").rstrip()
    v = raw.split("/", 1)[0].strip()
    if v == "T":
        return True
    if v == "F":
        return False
    if v == "":
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v.replace("D", "E"))
    except ValueError:
        return v


def parse_header(buf: bytes, off: int, base: int = 0) -> tuple[dict, int]:
    """Parse one FITS header starting at byte `off` of `buf`; return (cards, data offset in `buf`).

    `base` is the absolute file offset of buf[0] (non-zero for range-probe buffers); the
    header must start on a 2880-byte block boundary of the file.
    """
    if (base + off) % BLOCK:
        raise RawtagError(f"header offset {base + off} not block aligned")
    cards: dict = {}
    pos = off
    while True:
        if pos + 80 > len(buf):
            raise RawtagError(f"header at {off} has no END within {len(buf)} bytes")
        card = buf[pos:pos + 80]
        try:
            text = card.decode("ascii")
        except UnicodeDecodeError as exc:
            raise RawtagError(f"non-ASCII header card at byte {pos}") from exc
        pos += 80
        key = text[:8].strip()
        if key == "END":
            break
        if text[8:10] == "= " and key:
            if key in cards:
                raise RawtagError(f"duplicate header keyword {key}")
            cards[key] = _value(text[10:])
    data_off = off + padded(pos - off)
    return cards, data_off


def data_size(cards: dict) -> int:
    naxis = int(cards.get("NAXIS", 0))
    if naxis == 0:
        return 0
    n = abs(int(cards["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        n *= int(cards[f"NAXIS{i}"])
    n = (n + int(cards.get("PCOUNT", 0))) * int(cards.get("GCOUNT", 1))
    return n


def padded(n: int) -> int:
    return ((n + BLOCK - 1) // BLOCK) * BLOCK


def columns(ev: dict) -> dict:
    """Return {TTYPE: (tform_code, repeat, byte_offset, width)} for a BINTABLE header."""
    out = {}
    off = 0
    for i in range(1, int(ev["TFIELDS"]) + 1):
        tform = str(ev[f"TFORM{i}"])
        m = _TFORM_RE.match(tform)
        if not m or m.group(2) not in _TFORM_BYTES:
            raise RawtagError(f"unsupported TFORM{i}={tform!r}")
        rep = int(m.group(1) or 1)
        width = rep * _TFORM_BYTES[m.group(2)]
        name = str(ev.get(f"TTYPE{i}", f"COL{i}")).strip().upper()
        if name in out:
            raise RawtagError(f"duplicate column name {name}")
        out[name] = (m.group(2), rep, off, width)
        off += width
    if off != int(ev["NAXIS1"]):
        raise RawtagError(f"TFORM widths sum to {off}, NAXIS1={ev['NAXIS1']}")
    return out


def check_primary(prim: dict, filename: str) -> None:
    want = {
        "SIMPLE": True, "NAXIS": 0, "TELESCOP": "HST", "INSTRUME": "COS",
        "DETECTOR": "FUV", "SEGMENT": "FUVA", "OBSMODE": "TIME-TAG", "FILETYPE": "SCI",
    }
    for k, v in want.items():
        got = prim.get(k)
        if (got.strip() if isinstance(got, str) else got) != v:
            raise RawtagError(f"primary {k}={got!r}, expected {v!r}")
    if str(prim.get("FILENAME", "")).strip().lower() != filename.lower():
        raise RawtagError(f"primary FILENAME={prim.get('FILENAME')!r} != {filename}")


def check_events(ev: dict) -> tuple[int, int]:
    """Validate the EVENTS header; return (row length, TIME byte offset)."""
    if ev.get("XTENSION") != "BINTABLE" or ev.get("EXTNAME") != "EVENTS":
        raise RawtagError(f"HDU 1 is {ev.get('XTENSION')!r}/{ev.get('EXTNAME')!r}, not BINTABLE/EVENTS")
    if int(ev.get("BITPIX", 0)) != 8 or int(ev.get("NAXIS", 0)) != 2 or int(ev.get("PCOUNT", -1)) != 0:
        raise RawtagError("EVENTS BITPIX/NAXIS/PCOUNT not 8/2/0")
    cols = columns(ev)
    if "TIME" not in cols:
        raise RawtagError("EVENTS has no TIME column")
    code, rep, off, _w = cols["TIME"]
    idx = [i for i in range(1, int(ev["TFIELDS"]) + 1) if str(ev[f"TTYPE{i}"]).strip().upper() == "TIME"][0]
    if code != "E" or rep != 1:
        raise RawtagError(f"TIME TFORM is {rep}{code}, expected 1E")
    for k in (f"TSCAL{idx}", f"TZERO{idx}"):
        if k in ev and float(ev[k]) != (1.0 if k.startswith("TSCAL") else 0.0):
            raise RawtagError(f"TIME has scaling keyword {k}={ev[k]}")
    if str(ev.get(f"TUNIT{idx}", "")).strip().lower() not in ("seconds", "s"):
        raise RawtagError(f"TIME unit {ev.get(f'TUNIT{idx}')!r}")
    if str(ev.get("EXPFLAG", "")).strip() != "NORMAL":
        raise RawtagError(f"EXPFLAG={ev.get('EXPFLAG')!r}, expected NORMAL")
    if not float(ev.get("EXPTIME", 0)) > 0:
        raise RawtagError(f"EXPTIME={ev.get('EXPTIME')!r}")
    return int(ev["NAXIS1"]), off


def walk(buf: bytes, filename: str) -> dict:
    """Validate the whole file structure; return layout info."""
    prim, off = parse_header(buf, 0)
    check_primary(prim, filename)
    ev, ev_data = parse_header(buf, off)
    rowlen, toff = check_events(ev)
    nrows = int(ev["NAXIS2"])
    ev_end = ev_data + rowlen * nrows
    if ev_end > len(buf):
        raise RawtagError(f"EVENTS data truncated: needs {ev_end} bytes, file has {len(buf)}")
    if any(buf[ev_end:ev_data + padded(rowlen * nrows)]):
        raise RawtagError("nonzero padding after EVENTS data")
    pos = ev_data + padded(rowlen * nrows)
    extra = []
    while pos < len(buf):
        h, d = parse_header(buf, pos)
        if h.get("XTENSION") is None:
            raise RawtagError(f"HDU at {pos} lacks XTENSION")
        extra.append(str(h.get("EXTNAME", "")).strip())
        pos = d + padded(data_size(h))
    if pos != len(buf):
        raise RawtagError(f"HDU chain ends at {pos}, file size {len(buf)}")
    if "GTI" not in extra:
        raise RawtagError(f"no GTI extension (extensions after EVENTS: {extra})")
    return {"prim": prim, "ev": ev, "data_off": ev_data, "rowlen": rowlen, "time_off": toff,
            "nrows": nrows, "extensions": extra}


def time_column_le(buf: bytes, data_off: int, rowlen: int, time_off: int, nrows: int) -> bytes:
    """Slice the big-endian float32 TIME field of every row and return it little-endian, bit-exact."""
    table = buf[data_off:data_off + rowlen * nrows]
    out = bytearray(4 * nrows)
    for j in range(4):
        out[3 - j::4] = table[time_off + j::rowlen]
    return bytes(out)


def f32_ulp(v: float) -> float:
    a = abs(v)
    if a < 2.0 ** -126:
        return 2.0 ** -149
    return 2.0 ** (math.frexp(a)[1] - 24)


def lattice_stats(values, exptime: float) -> dict:
    """Check non-decreasing, on the 32 ms lattice within f32 rounding, and within the exposure."""
    n = len(values)
    if n == 0:
        raise RawtagError("empty TIME column")
    prev = -math.inf
    max_dev_ulp = 0.0
    runs = 1
    for i, v in enumerate(values):
        if not math.isfinite(v):
            raise RawtagError(f"non-finite TIME at row {i}")
        if v < prev:
            raise RawtagError(f"TIME decreases at row {i}: {prev} -> {v}")
        if v != prev and i:
            runs += 1
        prev = v
        k = round(v / TICK)
        ref = struct.unpack("<f", struct.pack("<f", k * TICK))[0]
        dev = abs(v - ref) / f32_ulp(ref if ref else TICK)
        if dev > max_dev_ulp:
            max_dev_ulp = dev
    if max_dev_ulp > 2.0:
        raise RawtagError(f"TIME off the {TICK}s lattice by {max_dev_ulp:.2f} f32 ulp")
    first, last = values[0], values[-1]
    if first < 0:
        raise RawtagError(f"negative first TIME {first}")
    if last > exptime + END_SLACK:
        raise RawtagError(f"last TIME {last} exceeds EXPTIME {exptime} + {END_SLACK} s")
    return {"first": first, "last": last, "distinct_ticks": runs, "max_lattice_dev_ulp": round(max_dev_ulp, 3),
            "mean_events_per_tick": round(n / runs, 3),
            "end_overshoot_s": round(last - exptime, 4)}
